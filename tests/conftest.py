"""测试共享 fixtures。见 docs/DESIGN.md 各 feature 模块说明。"""
from __future__ import annotations

import struct

import pytest


# ---- YAMNet 输入约束（见 models/yamnet/README.md）----
SAMPLE_RATE = 16000
CHUNK_SECONDS = 0.96
# 一个 0.96s 片段的样本数与字节数（S16LE）
CHUNK_SAMPLES = int(SAMPLE_RATE * CHUNK_SECONDS)        # 15360
CHUNK_BYTES = CHUNK_SAMPLES * 2                         # 30720


@pytest.fixture
def sample_rate() -> int:
    return SAMPLE_RATE


@pytest.fixture
def chunk_bytes() -> int:
    return CHUNK_BYTES


@pytest.fixture
def silence_pcm(chunk_bytes) -> bytes:
    """静音 PCM 片段（全零）。"""
    return b"\x00" * chunk_bytes


@pytest.fixture
def loud_pcm(chunk_bytes) -> bytes:
    """满幅 PCM 片段（模拟高能量音频）。"""
    return struct.pack("<" + "h" * (chunk_bytes // 2), *([32767] * (chunk_bytes // 2)))


@pytest.fixture
def make_pcm(chunk_bytes):
    """工厂：生成指定振幅的 PCM 片段。"""
    def _make(amplitude: int = 0) -> bytes:
        return struct.pack("<" + "h" * (chunk_bytes // 2), *([amplitude] * (chunk_bytes // 2)))
    return _make


@pytest.fixture
def tmp_config(tmp_path):
    """工厂：把 dict 写成临时 YAML 配置，返回路径。"""
    import yaml

    def _write(cfg: dict, name: str = "config.yaml"):
        p = tmp_path / name
        p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        return p

    return _write


@pytest.fixture
def yamnet_labels_file(tmp_path):
    """生成 YAMNet 风格标签文件（含哭声相关类）。"""
    labels = [
        "Speech",
        "Crying, sobbing",     # 哭声
        "Screaming",           # 尖叫
        "Wail, moan",          # 哀鸣
        "Silence",
        "Music",
        "Noise",
    ]
    p = tmp_path / "labels.txt"
    p.write_text("\n".join(labels), encoding="utf-8")
    return p, labels
