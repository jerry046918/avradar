#!/usr/bin/env bash
# AVRadar 镜像一键发布：构建 → 冒烟测试 → docker save 出 tar（供 NAS docker load）
# 适用环境：git-bash / Docker Desktop。用法：
#   bash tools/release_image.sh            # 全流程
#   SMOKE_PORT=18081 bash tools/release_image.sh   # 冒烟端口被占时覆盖
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

IMAGE=avradar-webui
SMOKE_PORT="${SMOKE_PORT:-18080}"
SMOKE_NAME="avradar-smoke-$$"
SMOKE_DIR=""
CLEANED=0

cleanup() {
    if [ "$CLEANED" = 1 ]; then return 0; fi
    CLEANED=1
    docker rm -f "$SMOKE_NAME" >/dev/null 2>&1 || true
    if [ -n "$SMOKE_DIR" ]; then rm -rf "$SMOKE_DIR"; fi
    return 0
}
trap cleanup EXIT

fail() { echo "[$(date +%H:%M:%S)] FAIL: $*" >&2; exit 1; }
info() { echo "[$(date +%H:%M:%S)] $*"; }

# 网络提示：若 docker.io 不可达（拉取 python:3.12-slim 报 auth.docker.io 超时），
# 先从国内镜像源拉基础镜像并打本地 tag，之后构建走本地缓存：
#   docker pull docker.m.daocloud.io/library/python:3.12-slim
#   docker tag  docker.m.daocloud.io/library/python:3.12-slim python:3.12-slim

# 1. 版本号：优先 git tag（v*），无 tag 时用 时间戳-短sha 保证可排序
GIT_VER="$(git describe --tags --always --dirty)"
if [[ "$GIT_VER" =~ ^v ]]; then
    VER="$GIT_VER"
else
    VER="$(date +%Y%m%d-%H%M)-${GIT_VER}"
fi

# 构建注入用版本必须是合法 PEP440（hatch-vcs/setuptools-scm 会校验）:
#   v1.2.3-4-gabc.dirty → 1.2.3+4.gabc.dirty；无 tag 的 3abd8f0-dirty → 0.0.0.dev0+g3abd8f0.dirty
to_pep440() {
    local v="${1#v}"
    if [[ "$v" =~ ^([0-9]+(\.[0-9]+)+)(-(.*))?$ ]]; then
        local base="${BASH_REMATCH[1]}" rest="${BASH_REMATCH[4]}"
        if [ -n "$rest" ]; then
            rest="$(echo "$rest" | tr -c 'a-zA-Z0-9.' '.')"
            echo "${base}+${rest#.}"
        else
            echo "$base"
        fi
    else
        local sha="${v%%-*}"
        local dirt=""
        [[ "$v" == *dirty* ]] && dirt=".dirty"
        echo "0.0.0.dev0+g${sha}${dirt}"
    fi
}
BUILD_VERSION="$(to_pep440 "$GIT_VER")"
info "版本: $VER (构建注入: ${BUILD_VERSION})"

# 2. 构建（latest + 版本号双 tag）
info "构建镜像 ${IMAGE}:${VER} ..."
docker build --build-arg AVRADAR_VERSION="${BUILD_VERSION}" \
    -t "${IMAGE}:latest" -t "${IMAGE}:${VER}" .

# 3. 冒烟：独立容器 + 临时配置目录 + 随机 token（不复用 compose 卷，避免污染仓库目录）
SMOKE_DIR="$(mktemp -d)"
mkdir -p "${SMOKE_DIR}/config"
SMOKE_TOKEN="$(openssl rand -hex 16)"
info "冒烟测试容器 ${SMOKE_NAME} (端口 127.0.0.1:${SMOKE_PORT}) ..."
docker run -d --name "$SMOKE_NAME" \
    -p 127.0.0.1:${SMOKE_PORT}:8080 \
    -e AVRADAR_WEBUI__HOST=0.0.0.0 \
    -e AVRADAR_WEBUI__TOKEN="$SMOKE_TOKEN" \
    -v "${SMOKE_DIR}/config":/app/config \
    "${IMAGE}:${VER}" >/dev/null

# 4. 等待就绪（首启要写默认配置并导入爬虫模块，给足 60s）
for i in $(seq 1 30); do
    if curl -sf "http://127.0.0.1:${SMOKE_PORT}/health" >/dev/null 2>&1; then
        break
    fi
    if [ "$i" = 30 ]; then
        docker logs "$SMOKE_NAME" 2>&1 | tail -50
        fail "健康检查超时（60s）"
    fi
    sleep 2
done

curl -sf "http://127.0.0.1:${SMOKE_PORT}/health" | grep -q healthy || fail "/health 响应异常"
curl -sf "http://127.0.0.1:${SMOKE_PORT}/" | grep -qi html || fail "首页未返回 HTML"
# 鉴权冒烟：无 token 必须 401，带 token 必须 200
code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${SMOKE_PORT}/api/crawlers")
[ "$code" = "401" ] || fail "无 token 请求 /api/crawlers 期望 401，实际 $code（鉴权未生效？）"
curl -sf -H "X-API-Token: ${SMOKE_TOKEN}" "http://127.0.0.1:${SMOKE_PORT}/api/crawlers" >/dev/null \
    || fail "带 token 请求 /api/crawlers 失败"
# 版本注入验证（SETUPTOOLS_SCM_PRETEND_VERSION 是否生效）
IMG_VER="$(docker run --rm --entrypoint python "${IMAGE}:${VER}" -c "import importlib.metadata as m; print(m.version('avradar'))" 2>/dev/null || echo unknown)"
info "冒烟通过；镜像内包版本: ${IMG_VER}"

# 5. 清理冒烟容器
docker rm -f "$SMOKE_NAME" >/dev/null
rm -rf "$SMOKE_DIR"
SMOKE_DIR=""

# 6. 导出 tar + sha256（双 tag 存一个 tar，NAS docker load 后两个 tag 都恢复）
mkdir -p dist
TAR="dist/${IMAGE}-${VER}.tar"
info "导出 ${TAR} ..."
docker save "${IMAGE}:latest" "${IMAGE}:${VER}" -o "$TAR"
sha256sum "$TAR" > "${TAR}.sha256"

SIZE=$(du -h "$TAR" | cut -f1)
cat <<EOF

==================== 发布完成 ====================
产物:   ${TAR}  (${SIZE})
校验:   ${TAR}.sha256
版本:   ${VER}  (latest 同步指向此版本)
镜像内包版本: ${IMG_VER}

--- NAS 端操作 ---
1. 拷贝 tar 与 sha256 到 NAS，校验: sha256sum -c ${IMAGE}-${VER}.tar.sha256
2. 导入镜像: docker load -i ${IMAGE}-${VER}.tar
3. 准备目录 config/ media/，并让运行用户(默认 1000:1000)可写:
   chown -R 1000:1000 config media
   # 或在 compose 里加 user: "<uid>:gid>" 匹配共享目录属主（无需重建镜像）
4. docker-compose.yml 要点:
   image: ${IMAGE}:${VER}
   ports: ["8080:8080"]
   volumes: [./media:/app/media, ./config:/app/config]
   environment:
     - AVRADAR_CONFIG=/app/config/config.yml
     - AVRADAR_DATA_DIR=/app/config
     - AVRADAR_MEDIA_DIR=/app/media
     - AVRADAR_WEBUI__HOST=0.0.0.0        # 容器内必须显式监听 0.0.0.0
     - AVRADAR_WEBUI__TOKEN=<你的访问令牌> # 建议设置，局域网访问需携带
   # config 目录为空时首启自动生成默认配置
5. docker compose up -d && docker logs -f <容器名>
==================================================
EOF
