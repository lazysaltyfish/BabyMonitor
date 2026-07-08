"""health 单测（见 docs/DESIGN.md §5.2.5 健康与容灾）。

状态优先级：disconnected > degraded(stream) > degraded(inference stale) > healthy。
"""
from __future__ import annotations

import time

from src.health import HealthMonitor


class TestHealthEvaluation:
    def test_initial_state_before_anything(self):
        h = HealthMonitor(inference_stale_sec=10)
        state, detail = h.evaluate()
        # 初始：stream=connecting，无推理 → degraded
        assert state == "degraded"
        assert detail["inference_stale"] is True

    def test_healthy_when_stream_ok_and_inference_fresh(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("healthy")
        h.mark_inference()
        state, _ = h.evaluate()
        assert state == "healthy"

    def test_degraded_when_stream_not_healthy(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("connecting")
        h.mark_inference()
        assert h.evaluate()[0] == "degraded"

    def test_disconnected_takes_priority(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("disconnected", "watchdog_threshold")
        h.mark_inference()  # 推理虽新鲜，但流断了
        state, detail = h.evaluate()
        assert state == "disconnected"
        assert detail["stream_detail"] == "watchdog_threshold"

    def test_inference_stale_marks_degraded(self):
        h = HealthMonitor(inference_stale_sec=0.05)  # 极短阈值
        h.set_stream_state("healthy")
        h.mark_inference()
        time.sleep(0.1)  # 超过 stale_sec
        state, detail = h.evaluate()
        assert state == "degraded"
        assert detail["inference_stale"] is True

    def test_stream_state_transitions_recorded(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("connecting")
        assert h.evaluate()[1]["stream_state"] == "connecting"
        h.set_stream_state("healthy")
        h.mark_inference()
        assert h.evaluate()[1]["stream_state"] == "healthy"
        h.set_stream_state("degraded", "reconnect=3")
        detail = h.evaluate()[1]
        assert detail["stream_state"] == "degraded"
        assert detail["stream_detail"] == "reconnect=3"

    def test_mark_inference_after_stale_recovers(self):
        h = HealthMonitor(inference_stale_sec=0.05)
        h.set_stream_state("healthy")
        time.sleep(0.1)
        assert h.evaluate()[0] == "degraded"  # stale
        h.mark_inference()  # 恢复
        assert h.evaluate()[0] == "healthy"
