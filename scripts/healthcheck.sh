#!/usr/bin/env bash
# 全栈健康检查 + 看门狗（见 DESIGN.md §5.4.3 心跳与看门狗）
#
# 用法：
#   bash scripts/healthcheck.sh            # 一次性检查，打印报告
#   bash scripts/healthcheck.sh --watchdog # 看门狗模式（cron 每 1 分钟）：失败触发本地警报 + 发布 MQTT
# 依赖： docker, mosquitto_pub（可选，用于发布 watchdog 告警）
set -uo pipefail

cd "$(dirname "$0")/.."
WATCHDOG="${1:-}"

# 加载 .env（如存在）
if [[ -f .env ]]; then set -a; source .env; set +a; fi

MQTT_HOST="${MQTT_HOST:-127.0.0.1}"
MQTT_PORT="${MQTT_PORT:-1883}"
MQTT_USER="${MQTT_USER:-babymonitor}"
MQTT_PASSWORD="${MQTT_PASSWORD:-}"
TZ="${TZ:-Asia/Shanghai}"
CAM_ID="${CAM01_ID:-nursery_cam_01}"

FAILS=()
warn() { echo "[WARN] $*" >&2; FAILS+=("$*"); }
ok()   { echo "[OK]   $*"; }

# 1) Mosquitto 端口可达
if timeout 3 bash -c "echo > /dev/tcp/${MQTT_HOST}/${MQTT_PORT}" 2>/dev/null; then
  ok "Mosquitto ${MQTT_HOST}:${MQTT_PORT} 可达"
else
  warn "Mosquitto ${MQTT_HOST}:${MQTT_PORT} 不可达"
fi

# 2) 关键容器运行中（依赖 docker）
if command -v docker >/dev/null 2>&1; then
  for svc in mosquitto frigate homeassistant audio-cry-detect; do
    # 容器名：docker-compose.yml 里显式指定 container_name=babymonitor-${svc}（无后缀）。
    # 兼容回退：旧版自动生成的 babymonitor-${svc}-1 / babymonitor_${svc}_1。
    state=$(docker inspect -f '{{.State.Status}}' "babymonitor-${svc}" 2>/dev/null || \
            docker inspect -f '{{.State.Status}}' "babymonitor-${svc}-1" 2>/dev/null || \
            docker inspect -f '{{.State.Status}}' "babymonitor_${svc}_1" 2>/dev/null || \
            echo "missing")
    if [[ "$state" == "running" ]]; then ok "容器 $svc 运行中"
    else warn "容器 $svc 状态异常（$state）"; fi
  done
else
  warn "未找到 docker 命令，跳过容器检查"
fi

# 3) Intel iGPU 渲染节点存在（V2 硬解依赖；MVP 软解可忽略，仅提示）
if [[ -w /dev/dri/renderD128 ]]; then ok "iGPU 渲染节点 /dev/dri/renderD128 可写"
else echo "[INFO] /dev/dri/renderD128 不可写（MVP 软解忽略；V2 须修复）"; fi

# 4) 磁盘剩余空间（录像相关，见 §7）
disk_free_pct=$(df -P . | awk 'NR==2{print 100-$5}')
if (( disk_free_pct < 10 )); then warn "磁盘剩余 < 10%（${disk_free_pct}%），录像可能写满"
else ok "磁盘剩余 ${disk_free_pct}%"; fi

# ---- 汇总 ----
echo "----------------------------------------"
if (( ${#FAILS[@]} == 0 )); then
  echo "[RESULT] 全部健康 ✅"
  exit 0
else
  echo "[RESULT] ${#FAILS[@]} 项异常 ❌"
  if [[ "$WATCHDOG" == "--watchdog" ]]; then
    echo "[WATCHDOG] 触发本地警报 + 发布 MQTT 告警"
    # T3 本地警报（不依赖 HA）：尝试播放警报音
    if command -v paplay >/dev/null 2>&1 && [[ -f config/homeassistant/www/alert.wav ]]; then
      paplay config/homeassistant/www/alert.wav 2>/dev/null || true
    fi
    # 发布看门狗告警
    if command -v mosquitto_pub >/dev/null 2>&1; then
      ts=$(date -Iseconds)
      mosquitto_pub -h "$MQTT_HOST" -p "$MQTT_PORT" \
        -u "$MQTT_USER" -P "$MQTT_PASSWORD" \
        -t "babymonitor/system/alarm/watchdog" -r -m \
        "{\"camera_id\":\"$CAM_ID\",\"service\":\"watchdog\",\"timestamp\":\"$ts\",\"value\":\"degraded\",\"failures\":$(printf '%s\n' "${FAILS[@]}" | jq -R . | jq -s .)}"
    fi
  fi
  exit 1
fi
