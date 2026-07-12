"""
10 秒持续状态机（见 services/anti-suffocation/README.md 的「当前状态」）。

状态：CLEAR → PENDING → ALARM
- CLEAR：无危险姿态。
- PENDING：检测到危险姿态，但持续不足 persistence_sec。
- ALARM：危险姿态连续 ≥ persistence_sec（默认 10s）→ 发 CRITICAL。

复位规则：
- 出现 face_up → 立即回 CLEAR；
- 连续 N 帧 unknown（婴儿可能离床）→ 回 CLEAR；
- 进入 ALARM 后状态保持，直到危险姿态消除（发布 CLEAR）。

**关键**：本状态机不依赖 Motion 门控——即使婴儿静止（俯卧不动），
周期推理每 3s 仍会喂入观测，保证最危险状态被持续评估。
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

CLEAR = "CLEAR"
PENDING = "PENDING"
ALARM = "ALARM"


@dataclass
class FSMConfig:
    persistence_sec: float = 10.0
    clear_unknown_frames: int = 3


@dataclass
class _State:
    status: str = CLEAR
    danger_since: float | None = None
    unknown_streak: int = 0


class AlarmFSM:
    def __init__(self, cfg: FSMConfig,
                 on_alarm: Callable[[str], None] | None = None) -> None:
        self.cfg = cfg
        self._on_alarm = on_alarm
        self._s = _State()

    @property
    def status(self) -> str:
        return self._s.status

    def update(self, pose: str, ts: float | None = None) -> str:
        """
        喂入一帧姿态观测，返回当前状态。
        pose ∈ {face_up, face_down, covered, unknown}
        """
        ts = ts if ts is not None else time.monotonic()
        s = self._s

        if pose == "face_up":
            self._reset(CLEAR, reason="face_up")
            return s.status

        if pose == "unknown":
            s.unknown_streak += 1
            if s.unknown_streak >= self.cfg.clear_unknown_frames:
                self._reset(CLEAR, reason="unknown_streak")
            return s.status
        s.unknown_streak = 0

        # pose 为危险类（face_down / covered）
        if s.danger_since is None:
            s.danger_since = ts
            if s.status == CLEAR:
                s.status = PENDING
                log.info("→ PENDING（检测到 %s）", pose)
        # 评估是否进入 ALARM
        if s.status == PENDING and (ts - s.danger_since) >= self.cfg.persistence_sec:
            s.status = ALARM
            log.warning("→ ALARM（%s 持续 %.1fs）", pose, ts - s.danger_since)
            if self._on_alarm:
                self._on_alarm(ALARM)
        return s.status

    def _reset(self, to: str, reason: str) -> None:
        s = self._s
        if s.status == to and s.danger_since is None and s.unknown_streak == 0:
            return
        prev = s.status
        s.status = to
        s.danger_since = None
        s.unknown_streak = 0
        if prev != to:
            log.info("复位 %s → %s（%s）", prev, to, reason)
            if self._on_alarm and prev == ALARM:
                self._on_alarm(CLEAR)
