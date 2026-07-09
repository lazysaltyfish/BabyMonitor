# 音频哭声检测微服务镜像（见 docs/DESIGN.md §5.2）
# 构建上下文须为项目根目录（为复用 services/shared，见 compose 中 build.context 注释）。
#
# 基础镜像用 ubuntu:22.04 而非 python:3.11-slim（Debian）—— Intel compute-runtime
# (intel-opencl-icd / NEO) 只在 Intel graphics repo 的 Ubuntu 构建里提供，Debian 无此包。
# 见 docs/DESIGN.md §9「GPU 容器配置」。
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Tokyo

# 装 tzdata，否则 TZ 环境变量无 zoneinfo 可解析、容器退回 UTC
# （DEBIAN_FRONTEND=noninteractive 避免 tzdata 配置交互卡住构建）
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

# ---- Intel GPU 运行时（OpenVINO GPU 插件依赖）----
# 必须用 Intel 官方 graphics repo，Ubuntu 默认源的版本太旧、与 Windows 侧驱动 ABI 不匹配。
# WSL2 下无 /dev/dri，GPU 经 /dev/dxg + WSL 提供的 libdxcore.so 访问（见 compose 的挂载）。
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

# ---- ffmpeg（拉流）+ Python ----
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        python3 python3-pip python3-dev \
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/bin/python

WORKDIR /app

# pip 镜像加速（可选，构建机可覆盖）
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
ENV PIP_NO_CACHE_DIR=1

# 先装依赖（利用层缓存）
COPY services/audio-cry-detect/requirements.txt /app/requirements.txt
RUN pip3 install -r /app/requirements.txt

# 拷贝源码 + 共享契约（路径相对于仓库根，即构建上下文）
COPY services/audio-cry-detect/src /app/src
COPY services/shared /app/shared

ENV PYTHONPATH=/app:/app/shared
# 关键：NEO 的 libigdrcl.so 需 dlopen WSL 提供的 libdxcore.so（/usr/lib/wsl/lib 由 compose 挂载）
ENV LD_LIBRARY_PATH=/usr/lib/wsl/lib
# 限制推理线程数：OpenVINO/onnxruntime 默认起 核数 个线程做并行，且 spin-wait，
# 导致 idle 时仍占满 CPU（实测 16 核机器 idle ~160%）。YAMNet 模型极小（推理 1ms），
# 单线程足够且更快（无线程同步开销）。
ENV OMP_NUM_THREADS=1
ENV OPENVINO_CPU_THREADS_NUM=1

# 健康检查：python 进程能执行
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import src.main" || exit 1

CMD ["python", "-m", "src.main", "--config", "/app/config.yaml"]
