"""
ONNX Runtime 推理后端（见 docs/DESIGN.md 的「当前音频管道与限制」）。

从 v1.1 的 YAMNetInference 直接 import onnxruntime 的逻辑剥离而来，
保留 EP 列表过滤 + CPU 兜底行为。
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


class ONNXRuntimeBackend:
    """onnxruntime InferenceSession 封装。

    execution_providers 为 None 时默认 CPU；列表中不支持的 EP 会被过滤，
    全部不支持则回退 CPUExecutionProvider（与 v1.1 行为一致）。
    """

    def __init__(self, model_path: str | Path,
                 execution_providers: list[str] | None = None) -> None:
        import onnxruntime as ort

        providers = execution_providers or ["CPUExecutionProvider"]
        # 过滤掉当前 onnxruntime 不支持的 EP（避免启动报错）
        available = ort.get_available_providers()
        providers = [p for p in providers if p in available] or ["CPUExecutionProvider"]
        log.info("ONNX Runtime 使用的执行提供者：%s", providers)

        self.session = ort.InferenceSession(str(model_path), providers=providers)
        self.input_name = self.session.get_inputs()[0].name

    def infer(self, wav: np.ndarray) -> np.ndarray:
        """输入 1D float32 波形，返回 1D 概率。"""
        outputs = self.session.run(None, {self.input_name: wav})
        probs = outputs[0]
        if probs.ndim == 2:
            probs = probs[0]
        return probs
