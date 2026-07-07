# 防窒息推理微服务镜像（V2，见 docs/DESIGN.md §6）
# ⚠️ 当前为脚手架：模型就绪后取消注释 + 填充实现。
FROM python:3.11-slim AS base

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 \
        libglib2.0-0 \
        intel-opencl-icd \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY services/anti-suffocation/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/anti-suffocation/src /app/src
COPY services/shared /app/shared

ENV PYTHONPATH=/app:/app/shared
ENV TZ=Asia/Shanghai

CMD ["python", "-m", "src.main", "--config", "/app/config.yaml"]
