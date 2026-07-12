"""health 单测（见 docs/DESIGN.md 的「Availability、health 与故障语义」）。

状态优先级：disconnected > degraded(stream) > degraded(inference stale) > healthy。
"""
from __future__ import annotations

import time

import src.health as health_module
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
        h.mark_inference(0.5)
        state, _ = h.evaluate()
        assert state == "healthy"

    def test_degraded_when_stream_not_healthy(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("connecting")
        h.mark_inference(0.5)
        assert h.evaluate()[0] == "degraded"

    def test_disconnected_takes_priority(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("disconnected", "watchdog_threshold")
        h.mark_inference(0.5)  # 推理虽新鲜，但流断了
        state, detail = h.evaluate()
        assert state == "disconnected"
        assert detail["stream_detail"] == "watchdog_threshold"

    def test_inference_stale_marks_degraded(self):
        h = HealthMonitor(inference_stale_sec=0.05)  # 极短阈值
        h.set_stream_state("healthy")
        h.mark_inference(0.5)
        time.sleep(0.1)  # 超过 stale_sec
        state, detail = h.evaluate()
        assert state == "degraded"
        assert detail["inference_stale"] is True

    def test_stream_state_transitions_recorded(self):
        h = HealthMonitor(inference_stale_sec=10)
        h.set_stream_state("connecting")
        assert h.evaluate()[1]["stream_state"] == "connecting"
        h.set_stream_state("healthy")
        h.mark_inference(0.5)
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
        h.mark_inference(0.5)  # 恢复
        assert h.evaluate()[0] == "healthy"


def test_mark_inference_records_confidence_and_wall_time(monkeypatch):
    monotonic = iter([20.0, 25.0])
    monkeypatch.setattr(
        health_module.time, "monotonic", lambda: next(monotonic)
    )
    monkeypatch.setattr(health_module.time, "time", lambda: 1000.0)
    monitor = HealthMonitor(inference_stale_sec=10)
    monitor.set_stream_state("healthy")
    monitor.mark_inference(0.83)

    state, detail = monitor.evaluate()

    assert state == "healthy"
    assert detail["inference_stale"] is False
    assert detail["latest_confidence"] == 0.83
    assert detail["last_inference_at"] == "1970-01-01T00:16:40.000+00:00"
