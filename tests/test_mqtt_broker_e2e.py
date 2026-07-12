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


def _wait_until(predicate, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition was not met before timeout")


def _docker_run(*args: str, timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _start_broker(container: str) -> None:
    result = _docker_run(
        "exec",
        container,
        "/bin/sh",
        "-c",
        "/usr/sbin/mosquitto -c /mosquitto/config/mosquitto.conf "
        ">/tmp/mosquitto.log 2>&1 & echo $! >/tmp/mosquitto.pid",
    )
    assert result.returncode == 0, result.stderr


def _stop_broker(container: str) -> None:
    result = _docker_run(
        "exec",
        container,
        "/bin/sh",
        "-c",
        "kill $(cat /tmp/mosquitto.pid)",
    )
    assert result.returncode == 0, result.stderr


def _broker_process_is_running(container: str) -> bool:
    result = _docker_run(
        "exec",
        container,
        "/bin/sh",
        "-c",
        "pid=$(cat /tmp/mosquitto.pid) && "
        "test -r /proc/$pid/stat && "
        "test \"$(cut -d ' ' -f 3 /proc/$pid/stat)\" != Z",
        timeout=5,
    )
    return result.returncode == 0


@pytest.mark.e2e
@pytest.mark.timeout(30)
def test_client_reconnects_when_disposable_broker_appears(tmp_path):
    _docker_preconditions()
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
    clients: list[MQTTClient] = []
    observer = None
    observer_started = False
    messages: dict[str, tuple[bytes, bool]] = {}
    messages_lock = threading.Lock()

    try:
        # Docker chooses the host port while only a sleep process is running.
        # This removes the free-port TOCTOU race and still lets the MQTT client
        # start before a broker listens.
        run = _docker_run(
            "run",
            "--detach",
            "--rm",
            "--name",
            container,
            "--publish",
            "127.0.0.1::1883",
            "--volume",
            f"{config}:/mosquitto/config/mosquitto.conf:ro",
            "--entrypoint",
            "/bin/sh",
            MOSQUITTO_IMAGE,
            "-c",
            "sleep 300",
        )
        assert run.returncode == 0, run.stderr
        port_result = _docker_run("port", container, "1883/tcp")
        assert port_result.returncode == 0, port_result.stderr
        port = int(port_result.stdout.strip().rsplit(":", 1)[1])

        def broker_accepts_connections() -> bool:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return True
            except OSError:
                return False

        _start_broker(container)
        _wait_until(lambda: _broker_process_is_running(container))
        _wait_until(broker_accepts_connections)

        legacy_topics = {
            "homeassistant/binary_sensor/smoke_cam/crying/config",
            "homeassistant/binary_sensor/bm/audio-cry-detect_health/config",
            "smoke-homeassistant/binary_sensor/smoke_cam/crying/config",
            "smoke-homeassistant/binary_sensor/bm/audio-cry-detect_health/config",
        }
        publisher = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"babymonitor-smoke-seed-{uuid.uuid4().hex}",
        )
        publisher.connect("127.0.0.1", port, keepalive=10)
        publisher.loop_start()
        try:
            _wait_until(publisher.is_connected)
            for topic in legacy_topics:
                info = publisher.publish(
                    topic,
                    payload='{"legacy": true}',
                    qos=C.QOS_AT_LEAST_ONCE,
                    retain=True,
                )
                info.wait_for_publish(timeout=5)
                assert info.is_published()
        finally:
            publisher.disconnect()
            publisher.loop_stop()

        _stop_broker(container)
        _wait_until(lambda: not _broker_process_is_running(container))

        pending = MQTTClient(
            host="127.0.0.1",
            port=port,
            username="smoke",
            password="smoke",
            camera_id="pending_cam",
            service=service,
            contract=contract,
        )
        clients.append(pending)
        pending.start()
        pending.stop()
        assert pending.lifecycle_state == "STOPPED"

        client = MQTTClient(
            host="127.0.0.1",
            port=port,
            username="smoke",
            password="smoke",
            camera_id=camera_id,
            service=service,
            contract=contract,
        )
        clients.append(client)
        client.start()
        _start_broker(container)
        _wait_until(lambda: _broker_process_is_running(container))
        _wait_until(lambda: client.lifecycle_state == "ONLINE")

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
        time.sleep(0.2)
        with messages_lock:
            assert legacy_topics.isdisjoint(messages)

        client.stop()
        _wait_until(
            lambda: messages.get(availability_topic, (b"", False))[0]
            == b"offline"
        )

        reconnecting = MQTTClient(
            host="127.0.0.1",
            port=port,
            username="smoke",
            password="smoke",
            camera_id=camera_id,
            service=service,
            contract=contract,
        )
        clients.append(reconnecting)
        reconnecting.start()
        _wait_until(lambda: reconnecting.lifecycle_state == "ONLINE")
        _stop_broker(container)
        _wait_until(lambda: reconnecting.lifecycle_state == "STARTED")
        reconnecting.stop()
        assert reconnecting.lifecycle_state == "STOPPED"
    finally:
        if observer is not None:
            if observer_started:
                observer.disconnect()
                observer.loop_stop()
        for active_client in clients:
            try:
                active_client.stop()
            except BaseException:
                pass
        _docker_run("rm", "--force", container, timeout=10)
