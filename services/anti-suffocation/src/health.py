"""健康监测（与音频微服务同构）。见 services/anti-suffocation/README.md。⚠️ V2 占位。"""
from __future__ import annotations


class HealthMonitor:
    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError(
            "V2 占位：复用 services/audio-cry-detect/src/health.py 实现。"
        )
