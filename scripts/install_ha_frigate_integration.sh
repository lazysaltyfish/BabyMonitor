#!/usr/bin/env bash
# 在 HA 机器上安装 Frigate HA 集成（第三方 custom_component）。
#
# 背景：Frigate 的 HA 集成不在 HA 核心仓库里，必须单独安装到
# /config/custom_components/frigate/。本脚本从 GitHub 下载最新 release 并安装。
#
# 本脚本跑在【HA 容器所在的宿主机】上，把文件放进 HA 的 config 目录
# （即 docker-compose 里 ./config/homeassistant 挂载到 /config 的那个目录）。
#
# 用法：
#   bash scripts/install_ha_frigate_integration.sh
#   bash scripts/install_ha_frigate_integration.sh /path/to/ha/config   # 指定 config 目录
#
# 装完后需重启 HA（docker compose restart homeassistant）让 HA 加载新集成。
# 集成加载后，在 HA 界面「设置→设备与服务→添加集成→Frigate」填 Frigate URL
# （或跑 scripts/init_ha_frigate.sh 自动创建 config entry）。
#
# 依赖：curl, tar, python3（解析 GitHub API JSON）。幂等：已装则跳过。
set -uo pipefail

# ---- 定位 HA config 目录 ----
HA_CONFIG="${1:-}"
if [[ -z "$HA_CONFIG" ]]; then
  # 默认：假设从仓库根运行，HA config 在 ./config/homeassistant
  SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
  REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
  HA_CONFIG="$REPO_ROOT/config/homeassistant"
fi

if [[ ! -d "$HA_CONFIG" ]]; then
  echo "[ERR] HA config 目录不存在: $HA_CONFIG" >&2
  echo "      用法: bash $0 /path/to/ha/config" >&2
  exit 1
fi

CC_DIR="$HA_CONFIG/custom_components"
FRIGATE_CC="$CC_DIR/frigate"

die() { echo "[ERR] $*" >&2; exit "${2:-1}"; }
info() { echo "[..] $*"; }
ok()   { echo "[OK] $*"; }

command -v curl >/dev/null || die "缺少 curl" 1
command -v tar  >/dev/null || die "缺少 tar" 1

# ---- 幂等：已装则报告版本 ----
if [[ -f "$FRIGATE_CC/manifest.json" ]]; then
  ver=$(python3 -c "import json;print(json.load(open('$FRIGATE_CC/manifest.json'))['version'])" 2>/dev/null || echo "?")
  ok "Frigate 集成已安装（v$ver），跳过。如需升级先删 $FRIGATE_CC 再重跑。"
  exit 0
fi

# ---- 获取最新 release ----
info "查询 Frigate HA 集成最新版本..."
release=$(curl -sf https://api.github.com/repos/blakeblackshear/frigate-hass-integration/releases/latest) \
  || die "无法访问 GitHub API（检查网络）" 1
tag=$(echo "$release" | python3 -c "import sys,json;print(json.load(sys.stdin)['tag_name'])") \
  || die "解析 release 信息失败" 1
tarball=$(echo "$release" | python3 -c "import sys,json;print(json.load(sys.stdin)['tarball_url'])")
ok "最新版本: $tag"

# ---- 下载并解压 ----
TMPDIR=$(mktemp -d)
trap 'rm -rf "$TMPDIR"' EXIT
info "下载 $tarball ..."
curl -sfL -o "$TMPDIR/frigate.tar.gz" "$tarball" || die "下载失败" 1
tar xzf "$TMPDIR/frigate.tar.gz" -C "$TMPDIR" || die "解压失败" 1

# 源码目录名形如 blakeblackshear-frigate-hass-integration-<sha>
SRC_DIR=$(find "$TMPDIR" -maxdepth 1 -type d -name "*frigate-hass-integration*" | head -1)
[[ -n "$SRC_DIR" ]] || die "解压后未找到源码目录" 1
[[ -d "$SRC_DIR/custom_components/frigate" ]] || die "源码里没有 custom_components/frigate" 1

# ---- 安装 ----
info "安装到 $FRIGATE_CC ..."
mkdir -p "$CC_DIR"
# 若有残留先清（比如上次装一半失败）
rm -rf "$FRIGATE_CC"
cp -r "$SRC_DIR/custom_components/frigate" "$FRIGATE_CC/"

ver=$(python3 -c "import json;print(json.load(open('$FRIGATE_CC/manifest.json'))['version'])" 2>/dev/null || echo "?")
ok "安装完成: Frigate HA 集成 v$ver → $FRIGATE_CC"
echo
echo "下一步："
echo "  1. 重启 HA:        docker compose restart homeassistant"
echo "  2. 创建集成 entry:  bash scripts/init_ha_frigate.sh   （或 HA 界面手动添加）"
echo "     界面：设置→设备与服务→添加集成→Frigate，填 Frigate URL（如 http://<frigate机IP>:5000）"
