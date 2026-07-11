"""Service entrypoint wiring boundary tests."""
from pathlib import Path


MAIN_SOURCE = Path("services/audio-cry-detect/src/main.py")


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
