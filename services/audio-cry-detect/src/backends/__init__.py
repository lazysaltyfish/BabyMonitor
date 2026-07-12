"""
推理后端抽象（见 docs/DESIGN.md 的「当前音频管道与限制」）。

把「如何跑模型」与「YAMNet 业务逻辑（标签解析、置信度聚合、PCM 归一化）」解耦。
业务层（yamnet_inference.YAMNetInference）只依赖这里定义的 Backend 协议，
不直接 import onnxruntime / openvino，从而可以按配置切换后端。

后端协议（每个实现须满足）：
    __init__(self, model_path: str | Path, **opts)
    infer(self, wav: np.ndarray) -> np.ndarray   # 输入 1D float32 波形，返回 1D 概率

注册：新后端在 _BACKENDS 字典登记名字 → 工厂函数。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

import numpy as np

log = logging.getLogger(__name__)


@runtime_checkable
class Backend(Protocol):
    """推理后端的最小契约。"""

    def infer(self, wav: np.ndarray) -> np.ndarray:  # pragma: no cover - 协议定义
        """输入 1D float32 波形，返回 1D 概率数组。"""
        ...


def _make_onnxruntime(model_path: Path, opts: dict[str, Any]) -> "Backend":
    from .onnxruntime_backend import ONNXRuntimeBackend
    return ONNXRuntimeBackend(model_path, execution_providers=opts.get("execution_providers"))


def _make_openvino(model_path: Path, opts: dict[str, Any]) -> "Backend":
    from .openvino_backend import OpenVINOBackend
    return OpenVINOBackend(model_path, device=opts.get("device", "GPU"))


# 后端名 → 工厂函数。延迟 import 避免无对应依赖的机器在 import 本模块时炸。
_BACKENDS: dict[str, Callable[[Path, dict[str, Any]], Backend]] = {
    "onnxruntime": _make_onnxruntime,
    "openvino": _make_openvino,
}


def available_backends() -> list[str]:
    """已登记的后端名。"""
    return list(_BACKENDS)


def get_backend(name: str, model_path: str | Path, opts: dict[str, Any] | None = None) -> Backend:
    """
    按名字构造后端实例。

    name: "onnxruntime" | "openvino"（大小写敏感）
    model_path: 模型文件路径（两个后端都能直接读 ONNX）
    opts: 后端特定选项
        - onnxruntime: {"execution_providers": [...]}
        - openvino:    {"device": "GPU"|"CPU"}
    """
    if name not in _BACKENDS:
        raise ValueError(
            f"未知推理后端 {name!r}。可选：{available_backends()}"
        )
    opts = opts or {}
    log.info("构造推理后端 %s（opts=%s）", name, opts)
    return _BACKENDS[name](Path(model_path), opts)
