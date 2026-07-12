import re
import subprocess
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]


def test_external_infrastructure_assets_are_not_tracked_project_files():
    forbidden = [
        "docker-compose.infra.yml.example",
        "scripts/init_ha_mqtt.sh",
        "scripts/init_ha_frigate.sh",
        "scripts/install_ha_frigate_integration.sh",
        "scripts/gen_mosquitto_passwords.sh",
    ]
    assert [path for path in forbidden if (PROJECT / path).exists()] == []


def test_external_infrastructure_config_has_no_tracked_files():
    result = subprocess.run(
        [
            "git",
            "ls-files",
            "--",
            "config/homeassistant",
            "config/frigate",
            "config/mosquitto",
        ],
        cwd=PROJECT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == []


def test_base_compose_has_no_external_services_or_gpu_mounts():
    source = (PROJECT / "docker-compose.yml").read_text()
    for forbidden in [
        "homeassistant:",
        "frigate:",
        "mosquitto:",
        "/dev/dxg",
        "/usr/lib/wsl",
        "/dev/dri",
    ]:
        assert forbidden not in source


def test_base_compose_env_file_defaults_to_dotenv_but_can_be_overridden():
    source = (PROJECT / "docker-compose.yml").read_text()

    assert "env_file: ${BABYMONITOR_ENV_FILE:-.env}" in source


def test_downloaded_yamnet_class_map_is_ignored():
    ignore = (PROJECT / ".gitignore").read_text()

    assert "models/yamnet/yamnet_class_map.csv" in ignore


def test_service_images_have_no_wsl_gpu_environment():
    source = "\n".join(
        path.read_text() for path in (PROJECT / "services").rglob("Dockerfile")
    )
    assert "/usr/lib/wsl" not in source


def test_audio_container_healthcheck_requires_mqtt_readiness_marker():
    dockerfile = (
        PROJECT / "services/audio-cry-detect/Dockerfile"
    ).read_text()

    assert "HEALTHCHECK" in dockerfile
    assert "--start-period=60s" in dockerfile
    assert "test -f /tmp/babymonitor-mqtt-ready" in dockerfile
    assert 'python -c "import src.main"' not in dockerfile


def test_runtime_source_has_no_direct_ha_or_frigate_links():
    source = "\n".join(
        path.read_text() for path in (PROJECT / "services").rglob("*.py")
    ).lower()
    for forbidden in [
        ":8123",
        ":5000",
        ":8554",
        ":8555",
        "homeassistant.local",
        "127.0.0.1",
    ]:
        assert forbidden not in source


def test_readme_describes_external_infrastructure_boundary():
    readme = (PROJECT / "README.md").read_text()
    assert "MQTT Discovery" in readme
    assert "外部" in readme
    assert "docker-compose.infra" not in readme
    assert "init_ha_" not in readme


def test_external_guide_does_not_require_ha_token_or_frigate_api():
    guide = (PROJECT / "docs/EXTERNAL_INTEGRATION.md").read_text().lower()
    assert "mqtt discovery" in guide
    assert "hass_token" not in guide
    assert ":8123/api" not in guide
    assert ":5000/api" not in guide


def test_docs_describe_actual_chunk_cadence_and_health_expiry():
    readme = (PROJECT / "README.md").read_text()
    design = (PROJECT / "docs/DESIGN.md").read_text()
    smoothing = (
        PROJECT / "services/audio-cry-detect/src/smoothing.py"
    ).read_text()
    audio_config = (
        PROJECT / "services/audio-cry-detect/config.example.yaml"
    ).read_text()
    for source in (readme, design):
        assert "0.96" in source
        assert "non-overlap" in source
        assert "5.76" in source
    assert "0.48 s hop" not in design
    assert "hop_seconds" in design
    assert "只用于平滑窗口容量" in design
    assert "2.9" not in smoothing
    assert "5.76" in smoothing
    assert "@0.48s/帧" not in smoothing
    assert "50% overlap" not in audio_config
    assert "只用于平滑窗口容量" in audio_config
    assert "health 报告本身停止" in design
    assert "推理线程停止时，health 会先降级，随后因无报告而过期" not in design


def test_external_guide_documents_discovery_prefix_and_safety_boundary():
    guide = (PROJECT / "docs/EXTERNAL_INTEGRATION.md").read_text()
    assert "不是医疗器械" in guide
    assert "MQTT_DISCOVERY_PREFIX" in guide
    assert "必须设置为同一个值" in guide
    assert "https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery" in guide


def test_docs_provide_executable_official_yamnet_labels_workflow():
    sources = [
        (PROJECT / "README.md").read_text(),
        (PROJECT / "models/yamnet/README.md").read_text(),
    ]
    for source in sources:
        assert "yamnet_class_map.csv" in source
        assert "curl -L --fail" in source
        assert "csv.DictReader" in source
        assert 'row["display_name"]' in source


def test_docs_explain_private_ca_mount_and_actual_unique_ids():
    readme = (PROJECT / "README.md").read_text()
    design = (PROJECT / "docs/DESIGN.md").read_text()
    for source in (readme, design):
        assert "MQTT_CA_CERT=/run/secrets/mqtt-ca.crt" in source
        assert "source: <host-ca-path>" in source
        assert "target: /run/secrets/mqtt-ca.crt" in source
        assert "read_only: true" in source
        assert "基础 Compose 不会自动挂载" in source
    assert "必需外部值" in readme
    assert "必需外部值" in design
    assert "{service}_crying" in design
    assert "{camera_id}_{service}_crying" in design
    assert "{camera_id}_{service}_{entity_key}" in design
    assert "legacy" in design.lower()
    assert "空 retained payload" in design


def test_docs_explain_env_file_override_and_manual_ha_acceptance_boundary():
    readme = (PROJECT / "README.md").read_text()
    guide = (PROJECT / "docs/EXTERNAL_INTEGRATION.md").read_text()

    assert "BABYMONITOR_ENV_FILE=.env.example" in readme
    assert "env_file" in readme
    for expected in [
        "自动出现",
        "LWT",
        "offline",
        "unavailable",
        "60 秒",
        "重启",
        "恢复",
        "不连接真实 Home Assistant",
    ]:
        assert expected in guide


def test_docs_cover_mqtt_readiness_qos_duplicates_and_legacy_acl_cleanup():
    readme = (PROJECT / "README.md").read_text()
    design = (PROJECT / "docs/DESIGN.md").read_text()
    guide = (PROJECT / "docs/EXTERNAL_INTEGRATION.md").read_text()

    for source in (readme, design):
        assert "MQTT readiness" in source
        assert "broker" in source
        assert "unhealthy" in source
        assert "60 秒启动宽限" in source
        assert "bm" in source
        assert "health" in source
    assert "QoS 1" in readme
    assert "可能重复" in readme
    for expected in [
        "临时 ACL",
        "管理员",
        "mosquitto_pub",
        "homeassistant/binary_sensor/{camera_id}/crying/config",
        "homeassistant/binary_sensor/bm/{service}_health/config",
        "-n -r -q 1",
        "旧 crying/health",
        "entity registry",
        "自动化",
        "不会尝试发布",
        "一次性",
    ]:
        assert expected in guide


def test_test_readme_describes_capabilities_without_test_count_snapshots():
    test_readme = (PROJECT / "tests/README.md").read_text()

    assert "不维护容易过期" in test_readme
    assert "本次文档更新时" not in test_readme
    assert re.search(r"\d+\s*(?:tests|个测试|项测试)", test_readme) is None


def test_current_docs_and_source_have_no_stale_design_section_references():
    tracked = subprocess.run(
        ["git", "ls-files"],
        cwd=PROJECT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    section_marker = chr(167)
    offenders = {}
    for relative in tracked:
        if relative.startswith("docs/superpowers/"):
            continue
        path = PROJECT / relative
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        matches = [
            f"{number}:{line}"
            for number, line in enumerate(text.splitlines(), 1)
            if section_marker in line
        ]
        if matches:
            offenders[relative] = matches
    assert offenders == {}
