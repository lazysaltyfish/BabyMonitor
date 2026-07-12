"""Disposable real-broker smoke tests for MQTT reconnect and retained state."""
from __future__ import annotations

import json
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


@pytest.fixture
def disposable_broker_host(tmp_path):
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
    try:
        yield container, port
    finally:
        _docker_run("rm", "--force", container, timeout=10)


def _start_observer(
    port: int,
    messages: dict[str, tuple[bytes, bool]],
    lock: threading.Lock,
):
    connected = threading.Event()

    def on_connect(obs, userdata, flags, reason_code, properties=None):
        assert reason_code == 0
        obs.subscribe("#", qos=C.QOS_AT_LEAST_ONCE)
        connected.set()

    def on_message(obs, userdata, message):
        with lock:
            messages[message.topic] = (message.payload, message.retain)

    observer = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"babymonitor-smoke-observer-{uuid.uuid4().hex}",
        clean_session=True,
    )
    observer.on_connect = on_connect
    observer.on_message = on_message
    observer.connect("127.0.0.1", port, keepalive=10)
    observer.loop_start()
    _wait_until(connected.is_set)
    return observer


def _stop_observer(observer) -> None:
    observer.disconnect()
    observer.loop_stop()


def _seed_retained(port: int, topics: set[str]) -> None:
    publisher = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"babymonitor-smoke-seed-{uuid.uuid4().hex}",
    )
    publisher.connect("127.0.0.1", port, keepalive=10)
    publisher.loop_start()
    try:
        _wait_until(publisher.is_connected)
        for topic in topics:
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


@pytest.mark.e2e
@pytest.mark.timeout(30)
def test_client_reconnects_when_delayed_broker_appears(disposable_broker_host):
    container, port = disposable_broker_host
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
    messages: dict[str, tuple[bytes, bool]] = {}
    messages_lock = threading.Lock()

    try:
        # The client starts while only the sleep container owns the random port.
        client.start()
        _start_broker(container)
        _wait_until(lambda: _broker_process_is_running(container))
        _wait_until(lambda: client.lifecycle_state == "ONLINE")
        observer = _start_observer(port, messages, messages_lock)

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
        with messages_lock:
            discovery = json.loads(messages[discovery_topic][0])
            availability = messages[availability_topic]
            state = json.loads(messages[status_topic][0])
        assert discovery["uniq_id"] == f"{camera_id}_{service}_crying"
        assert availability == (b"online", True)
        assert state["value"] == "off"
        assert messages[status_topic][1] is True

        client.stop()
        _wait_until(
            lambda: messages.get(availability_topic, (b"", False))[0]
            == b"offline"
        )
    finally:
        if observer is not None:
            _stop_observer(observer)
        client.stop()


@pytest.mark.e2e
@pytest.mark.timeout(30)
def test_client_deletes_seeded_legacy_retained_without_broker_restart(
    disposable_broker_host,
):
    container, port = disposable_broker_host
    _start_broker(container)
    _wait_until(lambda: _broker_process_is_running(container))

    camera_id = "legacy_cam"
    service = "audio-cry-detect"
    contract = C.MQTTContract("smoke-babymonitor", "homeassistant")
    legacy_topics = {
        f"homeassistant/binary_sensor/{camera_id}/crying/config",
        f"homeassistant/binary_sensor/bm/{service}_health/config",
    }
    _seed_retained(port, legacy_topics)

    seed_messages: dict[str, tuple[bytes, bool]] = {}
    seed_lock = threading.Lock()
    seed_observer = _start_observer(port, seed_messages, seed_lock)
    try:
        _wait_until(lambda: legacy_topics.issubset(seed_messages))
        with seed_lock:
            assert all(
                seed_messages[topic] == (b'{"legacy": true}', True)
                for topic in legacy_topics
            )
    finally:
        _stop_observer(seed_observer)

    migration_messages: dict[str, tuple[bytes, bool]] = {}
    migration_lock = threading.Lock()
    client = MQTTClient(
        host="127.0.0.1",
        port=port,
        username="smoke",
        password="smoke",
        camera_id=camera_id,
        service=service,
        contract=contract,
    )
    migration_observer = _start_observer(
        port, migration_messages, migration_lock
    )
    new_discovery = contract.discovery(
        "binary_sensor", camera_id, f"{service}_crying"
    )
    try:
        try:
            client.start()
            _wait_until(lambda: new_discovery in migration_messages)
        finally:
            _stop_observer(migration_observer)

        fresh_messages: dict[str, tuple[bytes, bool]] = {}
        fresh_lock = threading.Lock()
        fresh_observer = _start_observer(port, fresh_messages, fresh_lock)
        try:
            expected_current = {
                new_discovery,
                contract.availability(camera_id, service),
                contract.status(camera_id, "crying"),
            }
            _wait_until(lambda: expected_current.issubset(fresh_messages))
            time.sleep(0.2)
            with fresh_lock:
                assert legacy_topics.isdisjoint(fresh_messages)
                assert json.loads(
                    fresh_messages[new_discovery][0]
                )["uniq_id"] == f"{camera_id}_{service}_crying"
        finally:
            _stop_observer(fresh_observer)
    finally:
        client.stop()
