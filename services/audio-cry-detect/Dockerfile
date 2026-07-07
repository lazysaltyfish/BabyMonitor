# 音频哭声检测微服务镜像（见 docs/DESIGN.md §5.2）
# 构建上下文须为项目根目录（docker-compose.yml 已配置 context: ./services/audio-cry-detect，
# 但为复用 services/shared，构建上下文改为仓库根，见 compose 中 build.context 注释）。
FROM python:3.11-slim AS base

# ffmpeg 是拉流必需；libgl1/libglib 给 onnxruntime 用
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖（利用层缓存）
COPY services/audio-cry-detect/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# 拷贝源码 + 共享契约（路径相对于仓库根，即构建上下文）
COPY services/audio-cry-detect/src /app/src
COPY services/shared /app/shared

ENV PYTHONPATH=/app:/app/shared
ENV TZ=Asia/Shanghai

# 健康检查：python 进程能执行
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import src.main" || exit 1

CMD ["python", "-m", "src.main", "--config", "/app/config.yaml"]
