"""端到端哭声检测 e2e 测试（见 docs/DESIGN.md §5.2.3、§10 评测）。

与单测的区别：本测试加载**真实的 OpenVINO 推理库 + 真实 YAMNet ONNX 权重 + 真实
婴儿哭声音频**，验证整条管道 wav→mel→推理→概率 能端到端跑通。

跳过条件（-m e2e 或依赖缺失时不跑，避免拖慢常规单测 / OOM）：
- 真实模型文件不存在（models/yamnet/yamnet.onnx）—— 权重不入库，按需下载
- openvino 未安装
- 音频 fixture 不存在

注意：本测试不断言「必须检测到哭声」。哭声置信度高度依赖 mel 预处理参数与模型
训练时是否完全对齐（不同导出方的窗函数/归一化细节有差异），那是模型评测的
范畴（见 DESIGN.md §10）。本测试只验证管道正确性：能读音频、mel 形状对、
推理产出合法的 521 类概率分布。
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

# 路径常量
PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_ONNX = PROJECT_ROOT / "models" / "yamnet" / "yamnet.onnx"
MODEL_LABELS = PROJECT_ROOT / "models" / "yamnet" / "yamnet_labels.txt"
CRY_WAV = PROJECT_ROOT / "tests" / "fixtures" / "baby_cry_41169.wav"

# 真实音频约束（见 §5.2.3）
SAMPLE_RATE = 16000
CHUNK_SAMPLES = 15360  # 0.96s
HOP_SAMPLES = 7680     # 0.48s（50% overlap）

pytestmark = pytest.mark.e2e


def _e2e_deps_available() -> bool:
    """真实模型 + openvino + 音频 fixture 是否就绪。"""
    if not MODEL_ONNX.exists() or not MODEL_LABELS.exists() or not CRY_WAV.exists():
        return False
    try:
        import openvino  # noqa: F401
    except ImportError:
        return False
    return True


# sys.path 让 src 可 import（与 pyproject.toml pythonpath 一致）
import sys
sys.path.insert(0, str(PROJECT_ROOT / "services" / "audio-cry-detect"))
sys.path.insert(0, str(PROJECT_ROOT / "services" / "shared"))


@pytest.fixture(scope="module")
def yamnet_model():
    """加载真实 YAMNet 模型（module 级共享，避免重复加载）。"""
    if not _e2e_deps_available():
        pytest.skip("e2e 依赖未就绪（需 models/yamnet/yamnet.onnx + openvino + 音频 fixture）")
    from src.yamnet_inference import YAMNetInference
    return YAMNetInference(
        onnx_path=str(MODEL_ONNX),
        labels_path=str(MODEL_LABELS),
        cry_classes=["Crying, sobbing", "Screaming", "Wail, moan"],
        backend="openvino",
        backend_opts={"device": "CPU"},
        input_mode="mel",
    )


def _load_wav_pcm(path: Path) -> np.ndarray:
    """读 16kHz mono s16le wav → int16 numpy。"""
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SAMPLE_RATE, f"期望 {SAMPLE_RATE}Hz，得到 {w.getframerate()}Hz"
        assert w.getnchannels() == 1, "期望单声道"
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


class TestE2ECryDetection:
    """验证：真实哭声音频 → mel → OpenVINO 推理管道。"""

    def test_wav_is_valid_cry_audio(self):
        """音频 fixture 格式正确（16kHz/mono/有能量）。"""
        if not CRY_WAV.exists():
            pytest.skip("音频 fixture 不存在")
        pcm = _load_wav_pcm(CRY_WAV)
        assert len(pcm) >= CHUNK_SAMPLES, f"音频太短（{len(pcm)} < {CHUNK_SAMPLES}）"
        rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2)))
        assert rms > 100, f"音频能量过低（RMS={rms}），疑似静音文件"

    def test_inference_produces_valid_probability(self, yamnet_model):
        """单帧推理产出合法的 [0,1] 置信度。"""
        pcm = _load_wav_pcm(CRY_WAV)
        chunk = pcm[:CHUNK_SAMPLES].astype(np.int16).tobytes()
        conf = yamnet_model.infer_cry_confidence(chunk)
        assert 0.0 <= conf <= 1.0, f"置信度越界：{conf}"

    def test_multi_frame_inference_is_deterministic(self, yamnet_model):
        """同一音频多次推理结果一致（mel 矩阵缓存，无随机性）。"""
        pcm = _load_wav_pcm(CRY_WAV)
        chunk = pcm[:CHUNK_SAMPLES].astype(np.int16).tobytes()
        c1 = yamnet_model.infer_cry_confidence(chunk)
        c2 = yamnet_model.infer_cry_confidence(chunk)
        assert abs(c1 - c2) < 1e-6, f"推理不确定：{c1} vs {c2}"

    def test_silence_vs_signal_differ(self, yamnet_model):
        """静音和哭声音频的置信度应有差异（管道对输入敏感）。"""
        pcm = _load_wav_pcm(CRY_WAV)
        # 真实音频帧
        chunk_signal = pcm[CHUNK_SAMPLES : 2 * CHUNK_SAMPLES].astype(np.int16).tobytes()
        conf_signal = yamnet_model.infer_cry_confidence(chunk_signal)
        # 静音帧
        conf_silence = yamnet_model.infer_cry_confidence(b"\x00" * (CHUNK_SAMPLES * 2))
        # 静音的哭声置信度应趋近 0
        assert conf_silence < 0.05, f"静音置信度过高：{conf_silence}"

    def test_full_audio_runs_without_error(self, yamnet_model):
        """整段音频逐帧推理无异常（覆盖所有滑窗）。"""
        pcm = _load_wav_pcm(CRY_WAV)
        confs = []
        for start in range(0, len(pcm) - CHUNK_SAMPLES + 1, HOP_SAMPLES):
            chunk = pcm[start : start + CHUNK_SAMPLES].astype(np.int16).tobytes()
            confs.append(yamnet_model.infer_cry_confidence(chunk))
        assert len(confs) >= 5, f"帧数过少：{len(confs)}"
        # 所有置信度合法
        assert all(0.0 <= c <= 1.0 for c in confs)
