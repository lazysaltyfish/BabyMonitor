"""
健康状态聚合（见 docs/DESIGN.md 的「Availability、health 与故障语义」）。

汇总两个信号源：
- FFmpeg 拉流状态（healthy/degraded/disconnected）；
- 最近一次推理时间戳（推理停顿 > stale_sec → degraded）。

对外给出整体 state 与最近 ts，供 main 周期发布。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone


class HealthMonitor:
    def __init__(self, inference_stale_sec: float = 10.0) -> None:
        self._lock = threading.Lock()
        self._stream_state = "connecting"
        self._stream_detail: str | None = None
        self._last_inference_ts: float | None = None
        self._latest_confidence: float | None = None
        self._last_inference_at: str | None = None
        self._stale_sec = inference_stale_sec

    def set_stream_state(self, state: str, detail: str | None = None) -> None:
        with self._lock:
            self._stream_state = state
            self._stream_detail = detail

    def mark_inference(self, confidence: float) -> None:
        with self._lock:
            self._last_inference_ts = time.monotonic()
            self._latest_confidence = confidence
            self._last_inference_at = datetime.fromtimestamp(
                time.time(), tz=timezone.utc
            ).isoformat(timespec="milliseconds")

    def evaluate(self) -> tuple[str, dict]:
        with self._lock:
            now = time.monotonic()
            inf_stale = (
                self._last_inference_ts is None
                or (now - self._last_inference_ts) > self._stale_sec
            )
            if self._stream_state == "disconnected":
                state = "disconnected"
            elif self._stream_state != "healthy":
                state = "degraded"
            elif inf_stale:
                state = "degraded"
            else:
                state = "healthy"
            detail = {
                "stream_state": self._stream_state,
                "stream_detail": self._stream_detail,
                "inference_stale": inf_stale,
                "latest_confidence": self._latest_confidence,
                "last_inference_at": self._last_inference_at,
            }
            return state, detail
