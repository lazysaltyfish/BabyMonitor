#!/usr/bin/env bash
# 生成 Mosquitto 密码文件（见 DESIGN.md §5.5 安全加固）
#
# 用法： bash scripts/gen_mosquitto_passwords.sh
# 依赖： docker（用 eclipse-mosquitto 镜像里的 mosquitto_passwd 工具）
# 读 .env 中的账号/密码，生成 config/mosquitto/passwords（已被 .gitignore 排除）。
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "[ERROR] 未找到 .env，请先 cp .env.example .env 并填入凭据" >&2
  exit 1
fi

# shellcheck disable=SC1091
set -a; source .env; set +a

: "${MQTT_USER:?MQTT_USER 未设置}"
: "${MQTT_PASSWORD:?MQTT_PASSWORD 未设置}"
: "${FRIGATE_MQTT_USER:=frigate}"
: "${FRIGATE_MQTT_PASS:?FRIGATE_MQTT_PASS 未设置}"
: "${HA_MQTT_USER:=homeassistant}"
: "${HA_MQTT_PASS:?HA_MQTT_PASS 未设置}"

PW_DIR="$(pwd)/config/mosquitto"
mkdir -p "$PW_DIR"
PW_FILE="$PW_DIR/passwords"

# 生成密码文件：优先用宿主机本地 mosquitto_passwd（若装了 mosquitto-clients/mosquitto），
# 否则回退到 docker（用 eclipse-mosquitto 镜像里的工具）。
gen_via_local() {
  if ! command -v mosquitto_passwd >/dev/null 2>&1; then
    return 1
  fi
  echo "[INFO] 用本地 mosquitto_passwd 生成..."
  mosquitto_passwd -c -b "$PW_FILE" "$MQTT_USER"         "$MQTT_PASSWORD"
  mosquitto_passwd    -b "$PW_FILE" "$FRIGATE_MQTT_USER" "$FRIGATE_MQTT_PASS"
  mosquitto_passwd    -b "$PW_FILE" "$HA_MQTT_USER"      "$HA_MQTT_PASS"
  # 644：mosquitto 容器进程以 mosquitto 用户（uid 1883）运行，不属 root 组，
  # 640 会 "Unable to open pwfile"。644 让其可读。
  chmod 644 "$PW_FILE"
}

gen_via_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "[ERROR] 既无本地 mosquitto_passwd，也无 docker。请先安装其一：" >&2
    echo "  Debian/Ubuntu: sudo apt install mosquitto-clients" >&2
    echo "  或安装 Docker 后重试。" >&2
    return 1
  fi
  echo "[INFO] 本地无 mosquitto_passwd，回退用 docker 生成..."
  docker run --rm \
    -v "$PW_DIR:/out" \
    eclipse-mosquitto:2 sh -c "
      set -e
      mosquitto_passwd -c -b /out/passwords '$MQTT_USER'         '$MQTT_PASSWORD'
      mosquitto_passwd    -b /out/passwords '$FRIGATE_MQTT_USER' '$FRIGATE_MQTT_PASS'
      mosquitto_passwd    -b /out/passwords '$HA_MQTT_USER'      '$HA_MQTT_PASS'
      # 644 + chown：容器内以 root 生成，但 mosquitto 进程以 uid 1883 运行；
      # 宿主机文件若留 root 属主 + 640 会无法读取。见 gen_via_local 注释。
      chmod 644 /out/passwords
      chown 1000:1000 /out/passwords 2>/dev/null || true
    "
}

if gen_via_local || gen_via_docker; then
  :  # 成功
else
  exit 1
fi

echo "[OK] 已生成 $PW_FILE（账号：$MQTT_USER, $FRIGATE_MQTT_USER, $HA_MQTT_USER）"
echo "[WARN] 该文件含哈希凭据，已在 .gitignore 排除，请勿提交。"
