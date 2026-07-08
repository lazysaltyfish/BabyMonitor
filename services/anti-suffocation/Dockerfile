# 防窒息推理微服务镜像（V2，见 docs/DESIGN.md §6）
# ⚠️ 当前为脚手架：模型就绪后取消注释 + 填充实现。
#
# 与 audio-cry-detect 同样的 GPU 容器配置（ubuntu base + Intel graphics repo +
# LD_LIBRARY_PATH），见 docs/DESIGN.md §9「GPU 容器配置」。
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Shanghai

# ---- Intel GPU 运行时（OpenVINO GPU 插件依赖）----
RUN apt-get update && apt-get install -y --no-install-recommends \
        wget gpg ca-certificates \
    && wget -qO - https://repositories.intel.com/graphics/intel-graphics.key \
        | gpg --dearmor -o /usr/share/keyrings/intel-graphics.gpg \
    && echo 'deb [arch=amd64 signed-by=/usr/share/keyrings/intel-graphics.gpg] https://repositories.intel.com/graphics/ubuntu jammy unified' \
        > /etc/apt/sources.list.d/intel.gpu.list \
    && apt-get update && apt-get install -y --no-install-recommends \
        ocl-icd-libopencl1 \
        intel-opencl-icd \
        intel-level-zero-gpu \
        level-zero \
        libigdgmm12 \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-pip python3-dev \
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/bin/python

WORKDIR /app

ENV PIP_DISABLE_PIP_VERSION_CHECK=1
ENV PIP_NO_CACHE_DIR=1

COPY services/anti-suffocation/requirements.txt /app/requirements.txt
RUN pip3 install -r /app/requirements.txt

COPY services/anti-suffocation/src /app/src
COPY services/shared /app/shared

ENV PYTHONPATH=/app:/app/shared
ENV LD_LIBRARY_PATH=/usr/lib/wsl/lib

CMD ["python", "-m", "src.main", "--config", "/app/config.yaml"]
