"""Disposable real-broker smoke tests for MQTT reconnect and retained state."""
from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
import uuid

import paho.mqtt.client as mqtt
import pytest

import mqtt_contract as C
from src.mqtt_client import MQTTClient


MOSQUITTO_IMAGE = "eclipse-mosquitto:2"


def _docker_preconditions() -> None:
    try:
        daemon = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pytest.skip("Docker CLI/daemon is unavailable")
    if daemon.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    image = subprocess.run(
        ["docker", "image", "inspect", MOSQUITTO_IMAGE],
        check=False,
        capture_output=True,
        timeout=5,
    )
    if image.returncode != 0:
        pytest.skip(f"Docker image {MOSQUITTO_IMAGE} is unavailable")


def _unused_loopback_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_until(predicate, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition was not met before timeout")


@pytest.mark.e2e
@pytest.mark.timeout(30)
def test_client_reconnects_when_disposable_broker_appears(tmp_path):
    _docker_preconditions()
    port = _unused_loopback_port()
    container = f"babymonitor-mqtt-smoke-{uuid.uuid4().hex}"
    config = tmp_path / "mosquitto.conf"
    config.write_text(
        "listener 1883 0.0.0.0\n"
        "allow_anonymous true\n"
        "persistence false\n"
        "log_dest stdout\n",
        encoding="utf-8",
    )
    contract = C.MQTTContract("smoke-babymonitor", "smoke-homeassistant")
    camera_id = "smoke_cam"
    service = "audio-cry-detect"
    client = MQTTClient(
        host="127.0.0.1",
        port=port,
        username="smoke",
        password="smoke",
        camera_id=camera_id,
        service=service,
        contract=contract,
    )
    observer = None
    observer_started = False
    client_stopped = False
    messages: dict[str, tuple[bytes, bool]] = {}
    messages_lock = threading.Lock()

    try:
        # The application client must start before any broker is listening.
        client.start()

        run = subprocess.run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                container,
                "--publish",
                f"127.0.0.1:{port}:1883",
                "--volume",
                f"{config}:/mosquitto/config/mosquitto.conf:ro",
                MOSQUITTO_IMAGE,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert run.returncode == 0, run.stderr

        def broker_accepts_connections() -> bool:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return True
            except OSError:
                return False

        _wait_until(broker_accepts_connections)

        def on_connect(obs, userdata, flags, reason_code, properties=None):
            assert reason_code == 0
            obs.subscribe("#", qos=C.QOS_AT_LEAST_ONCE)

        def on_message(obs, userdata, message):
            with messages_lock:
                messages[message.topic] = (message.payload, message.retain)

        def start_observer():
            obs = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"babymonitor-smoke-observer-{uuid.uuid4().hex}",
                clean_session=True,
            )
            obs.on_connect = on_connect
            obs.on_message = on_message
            obs.connect("127.0.0.1", port, keepalive=10)
            obs.loop_start()
            return obs

        observer = start_observer()
        observer_started = True

        discovery_topic = contract.discovery(
            "binary_sensor", camera_id, f"{service}_crying"
        )
        availability_topic = contract.availability(camera_id, service)
        status_topic = contract.status(camera_id, "crying")

        def retained_startup_arrived() -> bool:
            with messages_lock:
                return all(
                    topic in messages
                    for topic in (
                        discovery_topic,
                        availability_topic,
                        status_topic,
                    )
                )

        _wait_until(retained_startup_arrived)
        observer.disconnect()
        observer.loop_stop()
        observer_started = False
        with messages_lock:
            messages.clear()
        observer = start_observer()
        observer_started = True
        _wait_until(retained_startup_arrived)
        with messages_lock:
            discovery = json.loads(messages[discovery_topic][0])
            availability = messages[availability_topic]
            state = json.loads(messages[status_topic][0])
        assert discovery["uniq_id"] == f"{camera_id}_{service}_crying"
        assert availability == (b"online", True)
        assert state["value"] == "off"
        assert messages[status_topic][1] is True

        client.stop()
        client_stopped = True
        _wait_until(
            lambda: messages.get(availability_topic, (b"", False))[0]
            == b"offline"
        )
    finally:
        if observer is not None:
            if observer_started:
                observer.disconnect()
                observer.loop_stop()
        if not client_stopped:
            try:
                client.stop()
            except BaseException:
                pass
        subprocess.run(
            ["docker", "rm", "--force", container],
            check=False,
            capture_output=True,
            timeout=10,
        )
