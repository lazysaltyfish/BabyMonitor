"""smoothing 单测：滑动窗口哭声判定（见 docs/DESIGN.md 的「当前音频管道与限制」）。

策略回顾：
- 进入 crying：窗口内连续 N 帧 ≥ threshold_on（默认 6 帧；生产 non-overlap 回调约 5.76s）
- 退出 crying：连续低置信（< threshold_off）超过 5s
"""
from __future__ import annotations

import pytest

from src.smoothing import CrySmoothing, SmoothingConfig


def make_smoother(**kw) -> CrySmoothing:
    defaults = dict(
        window_sec=3.0, threshold_on=0.80, threshold_off=0.50,
        min_consecutive_frames=6, hop_seconds=0.48,
    )
    defaults.update(kw)
    return CrySmoothing(SmoothingConfig(**defaults))


class TestEnterCrying:
    def test_silence_never_triggers(self):
        sm = make_smoother()
        for _ in range(20):
            crying, flipped = sm.update(0.0)
        assert crying is False
        assert flipped is False

    def test_single_high_frame_does_not_trigger(self):
        # 一帧高 → 不够连续，不触发（防误报）
        sm = make_smoother()
        crying, flipped = sm.update(0.95)
        assert crying is False

    def test_consecutive_high_frames_trigger(self):
        sm = make_smoother(min_consecutive_frames=6)
        results = [sm.update(0.95) for _ in range(6)]
        # 第 6 帧时应触发
        assert results[-1] == (True, True)

    def test_threshold_boundary(self):
        # 恰好等于 threshold_on → 视为达标（>=）
        sm = make_smoother(min_consecutive_frames=3, threshold_on=0.80)
        for _ in range(3):
            crying, _ = sm.update(0.80)
        assert crying is True

    def test_just_below_threshold_no_trigger(self):
        sm = make_smoother(min_consecutive_frames=3, threshold_on=0.80)
        for _ in range(10):
            crying, _ = sm.update(0.79)
        assert crying is False


class TestStayCrying:
    def test_remains_crying_on_continued_high(self):
        sm = make_smoother(min_consecutive_frames=3)
        for _ in range(3):
            sm.update(0.9)
        # 进入后继续喂高，状态稳定，flipped 仅在翻转那一帧为 True
        crying, flipped = sm.update(0.9)
        assert crying is True
        assert flipped is False

    def test_intermittent_low_resets_consecutive_counter(self):
        # 5 帧高 + 1 帧低 + 5 帧高：连续被打断，未达 6 帧 → 不触发
        sm = make_smoother(min_consecutive_frames=6)
        for _ in range(5):
            sm.update(0.95)
        sm.update(0.1)  # 打断
        for _ in range(5):
            crying, _ = sm.update(0.95)
        assert crying is False


class TestExitCrying:
    """退出条件：最近 3 帧全低于 threshold_off，且该低置信段
    从 low_since 起持续 ≥5s。下面用 hop=1s（每帧 1 秒）使时序清晰。"""

    def _enter_crying(self, sm, hop=1.0):
        t = 0.0
        for _ in range(sm.cfg.min_consecutive_frames):
            sm.update(0.9, t); t += hop
        assert sm.update(0.9, t)[0] is True  # 已进入 crying
        return t + hop  # 下一帧起点

    def test_exit_after_5s_low(self):
        # hop=1s：3 帧高进入 → 持续喂低。low_since 在「最近 3 帧全低」首次成立时设置，
        # 之后需 ts - low_since >= 5。喂 8 帧低（覆盖 3 帧填满 + 5s 持续）足够退出。
        sm = make_smoother(min_consecutive_frames=3, hop_seconds=1.0)
        t = self._enter_crying(sm)
        last = True
        for _ in range(8):
            last, _ = sm.update(0.1, t); t += 1.0
        assert last is False, f"期望退出 crying，实际 crying={last}"

    def test_brief_low_does_not_exit(self):
        # 仅 3 帧低（≈3s）不足 5s，不应退出
        sm = make_smoother(min_consecutive_frames=3, hop_seconds=1.0)
        t = self._enter_crying(sm)
        for _ in range(3):
            sm.update(0.1, t); t += 1.0
        # 此时 recent_below 已成立（low_since 已设），但持续 <5s
        crying, _ = sm.update(0.1, t); t += 1.0
        assert crying is True, "持续仅 4s（<5s）不应退出"

    def test_flip_flag_on_exit(self):
        sm = make_smoother(min_consecutive_frames=3, hop_seconds=1.0)
        t = self._enter_crying(sm)
        crying = flipped = None
        for _ in range(8):
            crying, flipped = sm.update(0.1, t); t += 1.0
        assert crying is False and flipped is True

    def test_recover_high_resets_low_timer(self):
        # 低置信中途插入高帧 → low_since 被清空，退出计时复位
        sm = make_smoother(min_consecutive_frames=3, hop_seconds=1.0)
        t = self._enter_crying(sm)
        # 4 帧低（low_since 已设）+ 1 帧高 + 又 5 帧低
        for _ in range(4):
            sm.update(0.1, t); t += 1.0
        sm.update(0.9, t); t += 1.0  # 高帧清空 low_since
        for _ in range(5):
            crying, _ = sm.update(0.1, t); t += 1.0
        # 高帧重置后，5 帧低 = 4s（首次 low_since 在第 3 帧低时设）<5s → 仍 crying
        # 注：5 帧 low 后 low_since 才满 2s（第3帧设 low_since），未退出
        assert crying is True
