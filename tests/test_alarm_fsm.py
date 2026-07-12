"""alarm_fsm 单测（V2，见 services/anti-suffocation/README.md）。

状态机：CLEAR → PENDING（检测到危险姿态）→ ALARM（持续 ≥ persistence_sec）
复位：face_up 立即 CLEAR；连续 N 帧 unknown → CLEAR。
关键：不依赖 Motion，即使婴儿静止也周期评估。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# anti-suffocation 模块路径
ANTI_SUFFOCATION_PATH = str(
    Path(__file__).resolve().parents[1] / "services" / "anti-suffocation"
)
sys.path.insert(0, ANTI_SUFFOCATION_PATH)
try:
    from src.alarm_fsm import AlarmFSM, FSMConfig, CLEAR, PENDING, ALARM
finally:
    sys.path.remove(ANTI_SUFFOCATION_PATH)
    sys.modules.pop("src", None)
    sys.modules.pop("src.alarm_fsm", None)


def make_fsm(persistence_sec=10.0, clear_unknown=3, on_alarm=None):
    return AlarmFSM(
        FSMConfig(persistence_sec=persistence_sec, clear_unknown_frames=clear_unknown),
        on_alarm=on_alarm,
    )


class TestInitialState:
    def test_starts_in_clear(self):
        assert make_fsm().status == CLEAR


class TestPendingTransition:
    def test_first_danger_frame_goes_pending(self):
        fsm = make_fsm()
        assert fsm.update("face_down", ts=0) == PENDING

    def test_covered_also_triggers_pending(self):
        fsm = make_fsm()
        assert fsm.update("covered", ts=0) == PENDING

    def test_face_up_stays_clear(self):
        fsm = make_fsm()
        assert fsm.update("face_up", ts=0) == CLEAR


class TestAlarmTransition:
    def test_persistence_reached_triggers_alarm(self):
        fsm = make_fsm(persistence_sec=10.0)
        fsm.update("face_down", ts=0)
        assert fsm.update("face_down", ts=5) == PENDING  # 未满 10s
        assert fsm.update("face_down", ts=11) == ALARM   # 满 10s

    def test_persistence_exactly_at_threshold(self):
        fsm = make_fsm(persistence_sec=10.0)
        fsm.update("face_down", ts=0)
        assert fsm.update("face_down", ts=10.0) == ALARM  # >= 10s

    def test_alarm_callback_invoked(self):
        events = []
        fsm = make_fsm(persistence_sec=10.0, on_alarm=events.append)
        fsm.update("face_down", ts=0)
        fsm.update("face_down", ts=11)
        assert events == [ALARM]

    def test_alternating_danger_classes_still_accumulate(self):
        # face_down 与 covered 交替仍算持续危险
        fsm = make_fsm(persistence_sec=10.0)
        fsm.update("face_down", ts=0)
        fsm.update("covered", ts=5)
        assert fsm.update("face_down", ts=11) == ALARM


class TestClearTransitions:
    def test_face_up_resets_from_pending(self):
        fsm = make_fsm(persistence_sec=10.0)
        fsm.update("face_down", ts=0)
        assert fsm.update("face_up", ts=3) == CLEAR
        # danger_since 复位，再次危险需重新计时
        fsm.update("face_down", ts=4)
        assert fsm.status == PENDING

    def test_face_up_resets_from_alarm_with_callback(self):
        events = []
        fsm = make_fsm(persistence_sec=10.0, on_alarm=events.append)
        fsm.update("face_down", ts=0)
        fsm.update("face_down", ts=11)
        assert events == [ALARM]
        assert fsm.update("face_up", ts=12) == CLEAR
        assert events == [ALARM, CLEAR]

    def test_unknown_streak_resets_at_threshold(self):
        fsm = make_fsm(persistence_sec=10.0, clear_unknown=3)
        fsm.update("face_down", ts=0)  # PENDING
        fsm.update("unknown", ts=1)
        fsm.update("unknown", ts=2)
        assert fsm.status == PENDING  # 仅 2 帧，未复位
        assert fsm.update("unknown", ts=3) == CLEAR  # 第 3 帧 → 复位

    def test_unknown_below_streak_keeps_pending(self):
        fsm = make_fsm(clear_unknown=3)
        fsm.update("face_down", ts=0)
        fsm.update("unknown", ts=1)
        assert fsm.status == PENDING

    def test_unknown_then_danger_resets_streak(self):
        fsm = make_fsm(clear_unknown=3)
        fsm.update("face_down", ts=0)
        fsm.update("unknown", ts=1)
        fsm.update("unknown", ts=2)
        fsm.update("face_down", ts=3)  # danger 打断 unknown streak
        assert fsm.status == PENDING  # 仍在危险计时


class TestAlarmPersistence:
    def test_alarm_persists_until_danger_clears(self):
        fsm = make_fsm(persistence_sec=10.0)
        fsm.update("face_down", ts=0)
        fsm.update("face_down", ts=11)
        assert fsm.status == ALARM
        # 继续危险 → 仍 ALARM
        assert fsm.update("face_down", ts=15) == ALARM
        assert fsm.update("face_down", ts=20) == ALARM

    def test_alarm_persists_through_unknown_below_streak(self):
        fsm = make_fsm(persistence_sec=10.0, clear_unknown=3)
        fsm.update("face_down", ts=0)
        fsm.update("face_down", ts=11)
        assert fsm.status == ALARM
        fsm.update("unknown", ts=12)  # 单帧 unknown 不足复位
        assert fsm.status == ALARM
