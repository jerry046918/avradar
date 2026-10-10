# ============================================
# Stage 1: Builder - 安装依赖
# ============================================
FROM python:3.12-slim AS builder

WORKDIR /app

# 使用阿里云镜像源加速
RUN sed -i 's/deb.debian.org/mirrors.aliyun.com/g' /etc/apt/sources.list.d/debian.sources

# 安装编译依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libxml2-dev \
    libxslt-dev \
    libjpeg-dev \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

# 复制 uv 二进制文件
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# 复制依赖文件并安装
COPY pyproject.toml uv.lock ./
RUN uv pip install --system --no-cache -i https://pypi.tuna.tsinghua.edu.cn/simple .

# ============================================
# Stage 2: Runtime - 最终运行镜像
# ============================================
FROM python:3.12-slim

LABEL maintainer="AVRadar"
LABEL description="AVRadar WebUI - AV Metadata Scraper"

# 设置环境变量
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV TZ=Asia/Shanghai

# 使用阿里云镜像源加速
RUN sed -i 's/deb.debian.org/mirrors.aliyun.com/g' /etc/apt/sources.list.d/debian.sources

# 只安装运行时必需的库（不含编译工具）
RUN apt-get update && apt-get install -y --no-install-recommends \
    libxml2 \
    libxslt1.1 \
    libjpeg62-turbo \
    zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

WORKDIR /app

# 从 builder 复制已安装的 Python 包
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# 复制项目代码
COPY avradar/ ./avradar/

# 复制资源文件（排除大文件）
COPY image/avradar.ico ./image/
COPY image/sub_mark.png ./image/
COPY image/unc_mark.png ./image/

# 复制数据文件
COPY data/ ./data/

# 创建数据目录
RUN mkdir -p /app/config /app/media

# 复制默认配置（如果存在）
COPY config.yml* ./

# 暴露端口
EXPOSE 8080

# 健康检查（使用 Python 内置库，无需 curl）
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')" || exit 1

# 启动命令
CMD ["python", "-m", "avradar.server"]
