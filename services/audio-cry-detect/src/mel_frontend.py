"""
YAMNet log-mel 频谱前端（见 docs/DESIGN.md §5.2.3）。

某些 YAMNet ONNX 导出的输入是已算好的 log-mel 频谱 (1,1,96,64)，而非原始波形
（波形版本的 mel 预处理已 bake 进图）。本模块把 16kHz PCM → log-mel 频谱，
参数严格对齐 YAMNet 官方 yamnet.py，喂给 mel 输入版模型。

YAMNet 官方 mel 参数：
  sample_rate  = 16000
  frame_length = 0.025s = 400 samples（STFT 窗）
  frame_step   = 0.010s = 160 samples（STFT hop）
  num_mel_bins = 64
  mel range    = 125 Hz ~ 7500 Hz
  log          = log(magnitude_mel + 0.001)
  0.96s 音频   → 96 帧（0.96 / 0.010 = 96）

纯 numpy 实现（STFT + 汉宁窗 + mel 滤波器组 + log），无 scipy 依赖，
便于容器内运行和单测。
"""
from __future__ import annotations

import numpy as np

# YAMNet 官方常量
SAMPLE_RATE = 16000
FRAME_LENGTH = 400       # 25ms
FRAME_STEP = 160         # 10ms
NUM_MEL_BINS = 64
MEL_LOWER_HZ = 125.0
MEL_UPPER_HZ = 7500.0
LOG_OFFSET = 0.001
# 0.96s → 96 帧 × 64 mel
NUM_FRAMES = 96


def _hertz_to_mel(f: float) -> float:
    """YAMNet 用的 mel 公式（与 tf.signal.mel_weighting 一致）。"""
    return 1127.0 * np.log(1.0 + f / 700.0)


def _mel_to_hertz(m: float) -> float:
    return 700.0 * (np.exp(m / 1127.0) - 1.0)


def _mel_weight_matrix(
    num_mel_bins: int = NUM_MEL_BINS,
    num_spectrogram_bins: int = FRAME_LENGTH // 2 + 1,
    sample_rate: int = SAMPLE_RATE,
    lower_hertz: float = MEL_LOWER_HZ,
    upper_hertz: float = MEL_UPPER_HZ,
) -> np.ndarray:
    """构造 mel 滤波器组 (num_spectrogram_bins × num_mel_bins)，对齐 tf.signal。"""
    lower_edge_mel = _hertz_to_mel(lower_hertz)
    upper_edge_mel = _hertz_to_mel(upper_hertz)
    # mel 中心点（三角形滤波器的顶点）
    mel_centers = np.linspace(lower_edge_mel, upper_edge_mel, num_mel_bins + 2)
    hz_centers = _mel_to_hertz(mel_centers)
    # 每个 STFT bin 对应的频率
    fft_freqs = np.linspace(0.0, sample_rate / 2.0, num_spectrogram_bins)

    # 三角形滤波器：对每个 mel bin，在两个斜边上线性插值
    weights = np.zeros((num_spectrogram_bins, num_mel_bins), dtype=np.float32)
    for i in range(num_mel_bins):
        lower = hz_centers[i]
        center = hz_centers[i + 1]
        upper = hz_centers[i + 2]
        # 上升边
        left = (fft_freqs - lower) / max(center - lower, 1e-6)
        # 下降边
        right = (upper - fft_freqs) / max(upper - center, 1e-6)
        tri = np.maximum(0.0, np.minimum(left, right))
        weights[:, i] = tri
    return weights


# 模块级缓存 mel 矩阵（构造一次复用）
_MEL_MATRIX: np.ndarray | None = None


def _get_mel_matrix() -> np.ndarray:
    global _MEL_MATRIX
    if _MEL_MATRIX is None:
        _MEL_MATRIX = _mel_weight_matrix()
    return _MEL_MATRIX


# 汉宁窗（缓存）
_HANNING: np.ndarray | None = None


def _get_hanning() -> np.ndarray:
    global _HANNING
    if _HANNING is None:
        _HANNING = np.hanning(FRAME_LENGTH).astype(np.float32)
    return _HANNING


def pcm_to_logmel(wav: np.ndarray) -> np.ndarray:
    """16kHz float32 波形 → log-mel 频谱，shape (1, 1, 96, 64)，喂 mel 输入版模型。

    wav: float32 1D 波形（已归一化到 [-1,1]），长度应 ≥ 15360（0.96s）。
    不足则零填充，超出则截断到 15360。
    """
    # 对齐到 0.96s = 15360 samples
    target = int(SAMPLE_RATE * 0.96)
    if len(wav) < target:
        wav = np.pad(wav, (0, target - len(wav)))
    elif len(wav) > target:
        wav = wav[:target]

    # 分帧：STFT。用 padding="SAME" 语义（对齐 tf.signal.stft），补零到 NUM_FRAMES 帧。
    # tf.signal STFT 对全长信号分帧：第 i 帧覆盖 [i*step, i*step+length)，不足则补零。
    num_frames = NUM_FRAMES  # YAMNet 固定 96 帧
    frames = np.zeros((num_frames, FRAME_LENGTH), dtype=np.float32)
    for i in range(num_frames):
        start = i * FRAME_STEP
        end = start + FRAME_LENGTH
        chunk = wav[start:end]
        frames[i, : len(chunk)] = chunk
    # 加汉宁窗 + FFT
    windowed = frames * _get_hanning()
    # rfft → 幅度谱（取模的平方）
    spec = np.abs(np.fft.rfft(windowed, n=FRAME_LENGTH)) ** 2  # (96, 201)
    # mel 滤波器组
    mel = spec @ _get_mel_matrix()  # (96, 64)
    # log
    log_mel = np.log(mel + LOG_OFFSET)
    # reshape 成模型期望 (1, 1, 96, 64)
    return log_mel[np.newaxis, np.newaxis, :, :].astype(np.float32)
