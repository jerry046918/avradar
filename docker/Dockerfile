FROM python:3.12-slim AS builder
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
RUN apt update && apt install -y git
COPY . .
RUN uv venv && \
    uv pip install --no-cache -i https://pypi.tuna.tsinghua.edu.cn/simple . && \
    rm -rf /app/.git

FROM python:3.12-slim as runner
WORKDIR /app
COPY --from=builder /app/ /app/
ENTRYPOINT ["/app/.venv/bin/javsp"]
CMD ["-i", "/video"]
