"""
YAMNet 推理（见 docs/DESIGN.md 的「当前音频管道与限制」）。

输入约束（关键）：
- 16 kHz 单声道 S16LE PCM；
- 每个推理片段 0.96 秒（= 15360 samples）；
- 模型的「输入」由 input_mode 决定（见下）：
  - "waveform"  模型直接吃波形，mel 预处理已 bake 进图
               （TF Hub Keras 版，scripts/convert_yamnet_tflite_to_onnx.py 转出）
  - "mel"       模型吃 log-mel 频谱 (1,1,96,64)，由 mel_frontend.py 算
               （Qualcomm YamNet.onnx，config 默认）
  两种模式各对应一种 ONNX 权重，不可混用：用 mel 版权重须 input_mode=mel。

输出：521 类概率；本模块聚焦哭声相关类别，聚合为单一 confidence。

运行时后端（v1.2 抽象）：不再直接 import onnxruntime，而是通过
backends.get_backend() 按 config.model.backend 选择：
- "openvino"   原生 OpenVINO（CPU，有 /dev/dri 时上 iGPU）
- "onnxruntime" ONNX Runtime + EP 列表
两者都能直接读 ONNX，无需转换。详见 src/backends/__init__.py。
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from .backends import get_backend
from .mel_frontend import pcm_to_logmel

log = logging.getLogger(__name__)

# 满幅 int16 归一化系数：32768.0（int16 范围 [-32768, 32767]）
_PCM_NORM = 32768.0


class YAMNetNotLoaded(RuntimeError):
    pass


def _pcm_int16_to_float32(pcm_int16: bytes) -> np.ndarray:
    """S16LE PCM 字节 → float32 波形（范围 [-1, 1]）。

    提为独立纯函数，便于单测且与推理后端解耦。
    """
    return np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32) / _PCM_NORM


class YAMNetInference:
    def __init__(self, onnx_path: str, labels_path: str, cry_classes: list[str],
                 backend: str = "onnxruntime",
                 backend_opts: dict | None = None,
                 input_mode: str = "waveform") -> None:
        self.onnx_path = Path(onnx_path)
        self.labels_path = Path(labels_path)
        self.cry_classes = cry_classes
        if not self.onnx_path.exists():
            raise FileNotFoundError(
                f"YAMNet ONNX 不存在：{self.onnx_path}。\n"
                "获取权重（二选一，须与 config 的 input_mode 对应）：\n"
                "  • mel 版（默认 input_mode=mel）：从 huggingface.co/qualcomm/YamNet\n"
                "    下载 YamNet.onnx，改名放入 models/yamnet/yamnet.onnx。\n"
                "  • 波形版（input_mode=waveform）：运行\n"
                "    scripts/convert_yamnet_tflite_to_onnx.py 转换 TF Hub 权重。"
            )
        # 输入模式：waveform（原始波形入图）或 mel（前端做 PCM→log-mel）
        if input_mode not in ("waveform", "mel"):
            raise ValueError(f"input_mode 须为 waveform|mel，得到 {input_mode!r}")
        self.input_mode = input_mode
        # 构造推理后端（onnxruntime / openvino），按 config 选择
        self.backend = get_backend(backend, str(self.onnx_path), backend_opts)
        # 兼容旧测试：onnxruntime 后端暴露 .session，供历史断言读取
        self.session = getattr(self.backend, "session", None)
        self.input_name = getattr(self.backend, "input_name", None)
        self.labels = self._load_labels()
        self.cry_indices = self._resolve_cry_indices()
        log.info(
            "YAMNet 加载完成（后端=%s），标签数=%d，哭声相关类别索引=%s",
            backend, len(self.labels), self.cry_indices,
        )

    # ------------------------------------------------------------------
    def _load_labels(self) -> list[str]:
        with self.labels_path.open("r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]

    def _resolve_cry_indices(self) -> list[int]:
        """把配置中的哭声类别名（可能为子串）解析为标签索引。"""
        indices: list[int] = []
        for cfg_name in self.cry_classes:
            matched = [
                i for i, lab in enumerate(self.labels)
                if cfg_name.lower() in lab.lower()
            ]
            if not matched:
                log.warning("哭声类别 %r 未在标签中匹配，跳过", cfg_name)
            indices.extend(matched)
        if not indices:
            raise ValueError(
                f"配置的 cry_classes {self.cry_classes} 在标签文件中全部未匹配"
            )
        return sorted(set(indices))

    # ------------------------------------------------------------------
    def infer_cry_confidence(self, pcm_int16: bytes) -> float:
        """
        输入 0.96s 的 16kHz mono S16LE PCM 字节，返回哭声置信度 [0,1]。

        聚合策略：在哭声相关类别上取最大概率（召回优先）。
        """
        wav = _pcm_int16_to_float32(pcm_int16)
        # mel 输入版模型需先做 PCM → log-mel (1,1,96,64)；waveform 版直接喂原始波形
        x = pcm_to_logmel(wav) if self.input_mode == "mel" else wav
        probs = self.backend.infer(x)
        # 取哭声类别集合内的最大概率作为该帧置信度
        return float(np.max(probs[self.cry_indices])) if self.cry_indices else 0.0
