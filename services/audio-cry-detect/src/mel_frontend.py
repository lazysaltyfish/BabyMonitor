"""
YAMNet log-mel 频谱前端（见 docs/DESIGN.md 的「当前音频管道与限制」）。

高通 AI Lab 发布的 YamNet.onnx（huggingface.co/qualcomm/YamNet）输入是已算好的
log-mel 频谱 (1,1,96,64)，而非原始波形。本模块把 16kHz PCM → log-mel 频谱。

预处理实现严格对齐 Qualcomm 官方预处理（其 app.py 调用的
torch_audioset.WaveformToInput，注释明说遵循 Google VGGish 输入流程），
等价于 torch 的 `Spectrogram(n_fft=512, power=1, center=True)` + `MelScale(htk)`。
关键点（与朴素 STFT 实现的差异）：

  sample_rate  = 16000
  win_length   = 400   (25ms 窗，汉宁窗 periodic)
  hop_length   = 160   (10ms hop)
  fft_length   = 512   ★ 窗 400 但 FFT 补零到 512（不是 400）
  num_mel_bins = 64
  mel range    = 125 Hz ~ 7500 Hz
  mel scale    = HTK   (2595·log10(1+f/700))，三角滤波器不做面积归一化
  power        = 1.0   ★ 幅度谱 |X|（不是功率谱 |X|²）
  center       = True  ★ reflect padding 前后各补 fft//2，窗中心对齐帧起点
  log          = log(mel + 0.001)

纯 numpy 实现（STFT + 汉宁窗 + mel 滤波器组 + log），无 scipy 依赖，
便于容器内运行和单测。
"""
from __future__ import annotations

import numpy as np

# YAMNet / VGGish 官方常量
SAMPLE_RATE = 16000
WIN_LENGTH = 400       # 25ms（汉宁窗长度）
HOP_LENGTH = 160       # 10ms
FFT_LENGTH = 512       # ★ FFT 补零长度（> WIN_LENGTH）
NUM_MEL_BINS = 64
MEL_LOWER_HZ = 125.0
MEL_UPPER_HZ = 7500.0
LOG_OFFSET = 0.001
# 0.96s 音频 → 96 帧 × 64 mel
NUM_FRAMES = 96


def _hertz_to_mel_htk(f: float) -> float:
    """HTK mel 公式（torch MelScale 默认，与 tf.signal 不同）。"""
    return 2595.0 * np.log10(1.0 + f / 700.0)


def _mel_to_hertz_htk(m: float) -> float:
    return 700.0 * (10 ** (m / 2595.0) - 1.0)


def _mel_filterbank(
    num_mel_bins: int = NUM_MEL_BINS,
    fft_length: int = FFT_LENGTH,
    sample_rate: int = SAMPLE_RATE,
    lower_hertz: float = MEL_LOWER_HZ,
    upper_hertz: float = MEL_UPPER_HZ,
) -> np.ndarray:
    """构造 mel 三角滤波器组 (fft_length//2+1, num_mel_bins)，对齐 torch MelScale(htk, norm=None)。

    即 VGGish / torch_audioset 用的滤波器：HTK mel 刻度，三角，不做面积/能量归一化。
    """
    num_spec_bins = fft_length // 2 + 1
    fft_freqs = np.fft.rfftfreq(fft_length, 1.0 / sample_rate)  # (num_spec_bins,)
    mel_min = _hertz_to_mel_htk(lower_hertz)
    mel_max = _hertz_to_mel_htk(upper_hertz)
    mel_points = np.linspace(mel_min, mel_max, num_mel_bins + 2)
    hz_points = _mel_to_hertz_htk(mel_points)

    fb = np.zeros((num_spec_bins, num_mel_bins), dtype=np.float32)
    for m in range(1, num_mel_bins + 1):
        left, center, right = hz_points[m - 1], hz_points[m], hz_points[m + 1]
        # 上升边
        up = (fft_freqs - left) / max(center - left, 1e-9)
        # 下降边
        down = (right - fft_freqs) / max(right - center, 1e-9)
        fb[:, m - 1] = np.maximum(0.0, np.minimum(up, down))
    return fb


# 模块级缓存 mel 矩阵（构造一次复用）
_MEL_MATRIX: np.ndarray | None = None


def _get_mel_matrix() -> np.ndarray:
    global _MEL_MATRIX
    if _MEL_MATRIX is None:
        _MEL_MATRIX = _mel_filterbank()
    return _MEL_MATRIX


# 汉宁窗（periodic，等价 torch.hann_window）
_HANNING: np.ndarray | None = None


def _get_hanning() -> np.ndarray:
    global _HANNING
    if _HANNING is None:
        _HANNING = np.hanning(WIN_LENGTH).astype(np.float32)
    return _HANNING


def pcm_to_logmel(wav: np.ndarray) -> np.ndarray:
    """16kHz float32 波形 → log-mel 频谱，shape (1, 1, 96, 64)，喂 mel 输入版模型。

    wav: float32 1D 波形（已归一化到 [-1,1]），长度应 ≥ 15680（0.98s，Qualcomm chunk）。
    不足则零填充，超出则截断。

    实现严格对齐 torch 的 center=True STFT：信号前后各 reflect-pad fft//2，
    再以 hop 滑窗取 win 长度帧。故对长度 N 的信号，帧数 = 1 + (N + fft - win) // hop；
    取前 NUM_FRAMES(96) 帧。
    """
    # Qualcomm chunk = 0.98s = 15680 samples（app.py CHUNK_LENGTH=0.98）
    target = int(SAMPLE_RATE * 0.98)
    if len(wav) < target:
        wav = np.pad(wav, (0, target - len(wav)))
    elif len(wav) > target:
        wav = wav[:target]

    # center=True：前后各 reflect-pad fft//2
    pad = FFT_LENGTH // 2
    x = np.pad(wav, pad, mode="reflect")

    # 分帧 + 加窗
    num_frames = NUM_FRAMES
    frames = np.empty((num_frames, WIN_LENGTH), dtype=np.float32)
    for i in range(num_frames):
        s = i * HOP_LENGTH
        frames[i] = x[s : s + WIN_LENGTH]
    windowed = frames * _get_hanning()

    # rfft → 幅度谱 power=1（取模，不是平方）
    spec = np.abs(np.fft.rfft(windowed, n=FFT_LENGTH))  # (96, 257)
    # mel 滤波器组
    mel = spec @ _get_mel_matrix()  # (96, 64)
    # log
    log_mel = np.log(mel + LOG_OFFSET)
    # reshape 成模型期望 (1, 1, 96, 64)
    return log_mel[np.newaxis, np.newaxis, :, :].astype(np.float32)
