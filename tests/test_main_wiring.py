"""Service entrypoint wiring and lifecycle boundary tests."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import src.main as main_module


MAIN_SOURCE = Path("services/audio-cry-detect/src/main.py")


def _run_main_with_fakes(monkeypatch, *, on_run=None):
    cfg = {
        "model": {
            "onnx_path": "/model.onnx",
            "labels_path": "/labels.txt",
            "cry_classes": ["Crying"],
        },
        "smoothing": {
            "window_sec": 3,
            "threshold_on": 0.8,
            "threshold_off": 0.5,
            "min_consecutive_frames": 2,
        },
        "health": {
            "inference_stale_sec": 10,
            "reconnect_initial_sec": 1,
            "reconnect_max_sec": 5,
            "watchdog_failures": 3,
        },
        "audio": {
            "sample_rate": 16000,
            "channels": 1,
            "chunk_seconds": 0.96,
            "hop_seconds": 0.48,
        },
        "camera": {"ffmpeg": {"extra_input_args": []}},
    }
    external = SimpleNamespace(
        mqtt_topic_prefix="baby",
        mqtt_discovery_prefix="ha",
        mqtt_host="broker.example",
        mqtt_port=1883,
        mqtt_username="user",
        mqtt_password="secret",
        camera_id="nursery",
        camera_audio_rtsp_url="rtsp://camera/audio",
        mqtt_tls=False,
        mqtt_ca_cert=None,
    )
    mqtt = MagicMock()
    audio = MagicMock()
    health_thread = MagicMock()
    health_thread.is_alive.return_value = False
    handlers = {}
    events = []

    class FakeEvent:
        def set(self):
            events.append("health_stop")

        def wait(self, timeout):
            return True

    monkeypatch.setattr(main_module, "load_config", lambda path: cfg)
    monkeypatch.setattr(
        main_module.ExternalSettings, "from_env", lambda: external
    )
    monkeypatch.setattr(main_module, "YAMNetInference", MagicMock())
    monkeypatch.setattr(main_module, "CrySmoothing", MagicMock())
    monkeypatch.setattr(main_module, "HealthMonitor", MagicMock())
    monkeypatch.setattr(main_module, "MQTTClient", lambda **kwargs: mqtt)
    monkeypatch.setattr(
        main_module, "FFmpegAudioSource", lambda *args, **kwargs: audio
    )
    monkeypatch.setattr(main_module.threading, "Event", FakeEvent)
    monkeypatch.setattr(
        main_module.threading, "Thread", MagicMock(return_value=health_thread)
    )
    monkeypatch.setattr(
        main_module.signal,
        "signal",
        lambda signum, handler: handlers.setdefault(signum, handler),
    )
    monkeypatch.setattr(main_module.sys, "argv", ["main", "--config", "test"])
    if on_run is not None:
        audio.run.side_effect = lambda: on_run(handlers, events)

    return mqtt, audio, health_thread, events


def test_main_uses_external_settings_and_has_no_local_infrastructure_defaults():
    source = MAIN_SOURCE.read_text()

    assert "ExternalSettings.from_env" in source
    assert 'cfg["mqtt"]' not in source
    assert 'cfg["camera"]["audio_rtsp_url"]' not in source
    assert "127.0.0.1" not in source
    assert "mosquitto" not in source.lower()


def test_successful_inference_records_confidence_for_health_diagnostics():
    source = MAIN_SOURCE.read_text()

    assert "health.mark_inference(conf)" in source


def test_health_loop_publishes_inference_diagnostics_every_15_seconds():
    source = MAIN_SOURCE.read_text()

    assert "while not stop.wait(15):" in source
    assert 'latest_confidence = detail.pop("latest_confidence")' in source
    assert 'last_inference_at = detail.pop("last_inference_at")' in source
    assert "mqtt_cli.publish_health(" in source
    assert "latest_confidence=latest_confidence" in source
    assert "last_inference_at=last_inference_at" in source
    assert "publish_state" not in source


def test_main_clears_stale_readiness_before_loading_config(
    monkeypatch, tmp_path
):
    import src.mqtt_client as mqtt_module

    marker = tmp_path / "stale-mqtt-ready"
    marker.write_text("online\n", encoding="utf-8")
    model = MagicMock()
    monkeypatch.setattr(mqtt_module, "MQTT_READINESS_PATH", marker)
    monkeypatch.setattr(
        main_module,
        "load_config",
        MagicMock(side_effect=RuntimeError("invalid config")),
    )
    monkeypatch.setattr(main_module, "YAMNetInference", model)
    monkeypatch.setattr(main_module.sys, "argv", ["main", "--config", "bad"])

    with pytest.raises(RuntimeError, match="invalid config"):
        main_module.main()

    assert not marker.exists()
    model.assert_not_called()


def test_main_stops_health_audio_and_mqtt_after_audio_source_returns(monkeypatch):
    mqtt, audio, health_thread, events = _run_main_with_fakes(monkeypatch)
    health_thread.join.side_effect = lambda **kwargs: events.append("health_join")
    audio.stop.side_effect = lambda: events.append("audio_stop")
    mqtt.stop.side_effect = lambda: events.append("mqtt_stop")

    assert main_module.main() == 0

    assert events == [
        "health_stop",
        "health_join",
        "audio_stop",
        "mqtt_stop",
    ]
    health_thread.join.assert_called_once()
    timeout = health_thread.join.call_args.kwargs["timeout"]
    assert 0 < timeout <= 10
    audio.stop.assert_called_once_with()
    mqtt.stop.assert_called_once_with()


def test_signal_exits_before_centralized_cleanup(monkeypatch):
    def on_run(handlers, events):
        handlers[main_module.signal.SIGTERM](main_module.signal.SIGTERM, None)

    mqtt, audio, health_thread, events = _run_main_with_fakes(
        monkeypatch, on_run=on_run
    )
    health_thread.join.side_effect = lambda **kwargs: events.append("health_join")
    audio.stop.side_effect = lambda: events.append("audio_stop")
    mqtt.stop.side_effect = lambda: events.append("mqtt_stop")

    def exit_after_recording(code):
        events.append("exit")
        raise SystemExit(code)

    monkeypatch.setattr(main_module.sys, "exit", exit_after_recording)

    with pytest.raises(SystemExit, match="0"):
        main_module.main()

    assert events == [
        "health_stop",
        "exit",
        "health_stop",
        "health_join",
        "audio_stop",
        "mqtt_stop",
    ]
    audio.stop.assert_called_once_with()
    mqtt.stop.assert_called_once_with()


def test_signal_system_exit_is_not_replaced_by_mqtt_cleanup_failure(monkeypatch):
    def on_run(handlers, events):
        handlers[main_module.signal.SIGTERM](main_module.signal.SIGTERM, None)

    mqtt, audio, health_thread, events = _run_main_with_fakes(
        monkeypatch, on_run=on_run
    )
    mqtt.stop.side_effect = RuntimeError("offline unavailable")

    with pytest.raises(SystemExit) as raised:
        main_module.main()

    assert raised.value.code == 0
    health_thread.join.assert_called_once()
    audio.stop.assert_called_once_with()
    mqtt.stop.assert_called_once_with()
