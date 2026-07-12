"""
滑动窗口平滑（见 docs/DESIGN.md 的「当前音频管道与限制」）。

策略（防误报）：
- 用 window_sec / hop_seconds 计算滑窗容量（默认 maxlen=6）；
- hop_seconds 不控制音频源；生产输入是 0.96s non-overlap 片段；
- 进入 crying：窗口内连续 N 帧置信度 > threshold_on（默认 0.80）；
- 退出 crying：连续低于 threshold_off（默认 0.50）超过 5s。

输出：is_crying 状态翻转事件（False→True / True→False）。
"""
from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class SmoothingConfig:
    window_sec: float = 3.0
    threshold_on: float = 0.80
    threshold_off: float = 0.50
    min_consecutive_frames: int = 6  # 生产 0.96s non-overlap 回调下约 5.76s
    hop_seconds: float = 0.48


class CrySmoothing:
    """逐帧喂入置信度，输出状态翻转。线程不安全（单生产者消费）。"""

    def __init__(self, cfg: SmoothingConfig) -> None:
        self.cfg = cfg
        window_frames = max(1, int(round(cfg.window_sec / cfg.hop_seconds)))
        self._window = deque(maxlen=window_frames)
        self._is_crying = False
        self._consecutive_high = 0
        self._low_since: float | None = None
        self._last_ts = time.monotonic()

    def update(self, confidence: float, ts: float | None = None) -> tuple[bool, bool]:
        """
        喂入一帧置信度，返回 (当前是否啼哭, 是否刚发生状态翻转)。
        """
        ts = ts if ts is not None else time.monotonic()
        self._window.append((ts, confidence))

        if confidence >= self.cfg.threshold_on:
            self._consecutive_high += 1
        else:
            self._consecutive_high = 0

        prev = self._is_crying

        # 进入 crying：连续达标
        if not self._is_crying and self._consecutive_high >= self.cfg.min_consecutive_frames:
            self._is_crying = True
            self._low_since = None
            log.info("→ 进入 crying（连续 %d 帧 ≥ %.2f）",
                     self._consecutive_high, self.cfg.threshold_on)

        # 退出 crying：窗口均值低于 threshold_off 且持续
        if self._is_crying:
            window_confs = [c for _, c in self._window]
            recent_below = all(c < self.cfg.threshold_off for c in window_confs[-3:])
            if recent_below:
                if self._low_since is None:
                    self._low_since = ts
                elif ts - self._low_since >= 5.0:  # 5s 防抖
                    self._is_crying = False
                    self._consecutive_high = 0
                    log.info("← 退出 crying（连续 5s 低置信）")
            else:
                self._low_since = None

        flipped = self._is_crying != prev
        return self._is_crying, flipped
