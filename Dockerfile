# ============ Stage 1: builder ============
FROM python:3.12-slim AS builder
ARG AVRADAR_VERSION=0.0.0.dev0
# hatch-vcs 经由 setuptools-scm 识别此环境变量，使无 .git 的构建上下文也能注入真实版本号
ENV SETUPTOOLS_SCM_PRETEND_VERSION=${AVRADAR_VERSION}
WORKDIR /app
# 说明：lxml/Pillow 的 manylinux wheel 自带静态链接的 libxml2/libjpeg 等，
# 无需安装编译工具链与系统库（曾因源码构建时代遗留而装过 gcc/libxml2-dev）
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
# wheel 构建需要源码目录（[tool.hatch.build.targets.wheel] packages=["avradar"]）
COPY avradar/ ./avradar/
# 镜像源史：tuna 证书 2026-10-10 过期；aliyun 缺 uv.lock 钉住的个别 wheel —— 直连 pypi.org 最稳
RUN uv pip install --system --no-cache -i https://pypi.org/simple .

# ============ Stage 2: runtime ============
FROM python:3.12-slim
ARG AVRADAR_VERSION=0.0.0.dev0
ARG UID=1000
ARG GID=1000
LABEL org.opencontainers.image.title="AVRadar WebUI" \
      org.opencontainers.image.description="多源AV元数据刮削器 WebUI" \
      org.opencontainers.image.version=${AVRADAR_VERSION}
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    AVRADAR_VERSION=${AVRADAR_VERSION}
RUN groupadd -g ${GID} app && useradd -u ${UID} -g app -m -s /usr/sbin/nologin app
WORKDIR /app
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
# resource_path 依赖包目录的相对定位（/app/avradar → /app/data 与 /app/image）
COPY avradar/ ./avradar/
COPY image/ ./image/
COPY data/ ./data/
RUN mkdir -p /app/config /app/media && chown -R app:app /app/config /app/media
USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/health' % os.environ.get('AVRADAR_WEBUI__PORT','8080'), timeout=5)"
CMD ["python", "-m", "avradar.server"]
