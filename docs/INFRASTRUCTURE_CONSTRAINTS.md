# 基础设施约束（不可单测，改动须人工/部署验证）

> **给后续 AI Agent 的提示**：本文件列出的约束**无法被单元测试覆盖**（涉及 Docker 网络、HA 运行时配置、容器构建等基础设施层）。
> 你在修改相关文件时，**必须逐条核对遵守**。违反任一条都会导致部署时出现难以排查的故障（recovery mode、拉不到流、实体 unknown、时区错乱等）。
> 这些约束都来自真实部署踩坑，每条附有根因和后果。改动后请重新通读本文件，确认没有破坏既有约束。

---

## 1. docker-compose.yml —— 容器网络与凭据

### 1.1 Frigate / HA / audio-cry-detect 必须用 host 网络

**位置**：`docker-compose.yml` 的 `frigate`/`homeassistant`/`audio-cry-detect` 三个服务的 `network_mode: host`

**约束**：这三个服务**不能改回 bridge 网络**。

**根因**：WSL2 下 Docker bridge 网络无法 NAT 到局域网摄像头（如 192.168.1.x:554），实测报 `Operation not permitted`。只有 host 模式直接共享宿主机网络栈才能访问局域网设备。Frigate 拉视频流、audio 拉音频流、HA 发局域网发现都依赖此。

**违反后果**：audio-cry-detect 的 ffmpeg 拉不到 RTSP → 主线程阻塞在管道读 → 不推理不发心跳 → HA 显示 disconnected/unknown，且无任何错误日志（看起来像卡死）。

### 1.2 mosquitto 用 bridge + ports 映射（不是 host）

**位置**：`docker-compose.yml` 的 `mosquitto` 服务

**约束**：mosquitto 保持 bridge 网络 + `ports: ["1883:1883"]`。**不要**给它加 host 网络（会和 HA 的 1883 冲突）。

### 1.3 mosquitto healthcheck 必须注入 MQTT 凭据

**位置**：`docker-compose.yml` mosquitto 段的 `environment`（`MQTT_USER`/`MQTT_PASSWORD`）

**约束**：mosquitto 容器不在 `env_file` 列表里，healthcheck 用的 `$MQTT_USER`/`$MQTT_PASSWORD` 必须在 `environment` 里显式注入。

**根因**：mosquitto 开了 `allow_anonymous false`，healthcheck 不带凭据会被拒绝（`not authorised`），导致容器显示 unhealthy（实际 broker 正常）。

**违反后果**：`docker compose ps` 永远显示 mosquitto unhealthy，误导排查。

### 1.4 audio-cry-detect 不监听任何端口

**约束**：audio-cry-detect 是纯出站服务（拉 RTSP + 连 MQTT），不监听端口。改 host 网络不会端口冲突。**不要**给它加 `ports` 映射。

---

## 2. services/audio-cry-detect/Dockerfile —— 时区与 tzdata

### 2.1 必须装 tzdata 包

**位置**：`Dockerfile` 第 14 行 `apt-get install tzdata`

**约束**：Ubuntu 基础镜像**默认不带 tzdata**，只设 `ENV TZ=Asia/Tokyo` 不装包，TZ 无法被解析，容器退回 UTC。

**违反后果**：日志时间戳比实际早 9 小时（UTC），心跳里的 timestamp 也错，排查时序混乱。**注意：这个 bug 不会报错**，容器看起来正常，只有时间全错。

### 2.2 DEBIAN_FRONTEND=noninteractive 必须在装 tzdata 前

**约束**：`ENV DEBIAN_FRONTEND=noninteractive` 必须在 `RUN apt-get install tzdata` 之前，否则 tzdata 安装时会弹交互式配置界面卡住构建。

---

## 3. config/frigate/config.yml —— Frigate 配置

### 3.1 禁止加 home_assistant: true

**位置**：`config.yml` mqtt 段下方

**约束**：**不要**加 `home_assistant: true`。Frigate 0.14+ 已移除此 key。

**根因**：加了会触发配置验证错误（`Extra inputs are not permitted`），Frigate 进入 **safe mode**，不正常拉流、疯狂刷 `record.maintainer` 错误。

**违反后果**：Frigate safe mode，摄像头不工作，camera 实体消失。

**正确做法**：camera 实体由 HA Frigate 集成（custom_component）提供，见 `scripts/install_ha_frigate_integration.sh`。

### 3.2 go2rtc 必须是顶层 key

**约束**：`go2rtc` 必须在 config.yml 顶层，不能放 `cameras` 下。新版 Frigate 强制要求。

---

## 4. config/homeassistant/configuration.yaml —— HA 配置兼容性

> HA 2026.x 收紧了 schema，以下每条违反都会导致对应集成加载失败 → 进 recovery mode。

### 4.1 禁止写 http 块（除非配反向代理）

**约束**：不要加 `http:` 块设 `use_x_forwarded_for`/`ip_ban_enabled`/`login_attempts_threshold`。

**根因**：HA 2026.x 把这三个归入 proxy 分组，出现任一项就要求连同 `trusted_proxies` 一起给。只写部分会报 `some but not all values in the same group` → http 非法 → 连带拖垮 websocket_api / network / frontend → **recovery mode**。

**正确做法**：纯内网无反向代理时，整个 `http:` 块省略，用 HA 默认（监听 :8123）。

### 4.2 lovelace dashboard 的 url path 必须含连字符

**位置**：`configuration.yaml` lovelace.dashboards 下的 key

**约束**：dashboard 的 url path（如 `babymonitor-dashboard`）**必须含 `-`**。用 `babymonitor`（无连字符）会报 `Url path needs to contain a hyphen` → lovelace 失败 → frontend 失败 → **recovery mode**。

### 4.3 mqtt 块禁止写连接参数

**约束**：`mqtt:` 块**只允许放平台实体**（如手动定义的 watchdog binary_sensor）。**禁止**写 `broker`/`port`/`username`/`password`/`discovery`/`discovery_prefix`。

**根因**：HA 2026.x 移除了 YAML 里的 MQTT 连接参数，这些 key 现在全部 `invalid option` → mqtt 集成失败 → discovery 不工作 → 所有业务实体消失。

**正确做法**：MQTT 连接走 UI config entry（`scripts/init_ha_mqtt.sh`）。

### 4.4 template 传感器必须用顶层 template: key

**约束**：template 传感器写在顶层 `template:` 下，**不要**用旧的 `sensor: - platform: template` 写法。

**根因**：旧写法报 `Configuring the template integration under the sensor platform key is not supported`，传感器不生效。

### 4.5 MQTT discovery 的 name 用英文（避免拼音 entity_id）

**约束**：所有 MQTT discovery payload 的 `name` 字段用英文。

**根因**：HA 用 name 的 slug 生成 entity_id，中文 name 会被 slugify 成拼音（如"哭声"→`ku_sheng`），导致 automations/dashboards 引用的英文 entity_id 对不上。

### 4.6 secrets.yaml 不入库（仅 secrets.yaml.example）

**约束**：`config/homeassistant/secrets.yaml` 含真实凭据，被 `.gitignore` 排除。只有 `secrets.yaml.example` 模板入库。

---

## 5. services/audio-cry-detect/config.example.yaml —— MQTT broker 地址

### 5.1 mqtt.host 必须用 ${MQTT_HOST} 占位符

**位置**：`config.example.yaml` 的 `mqtt.host`

**约束**：`mqtt.host` 必须是 `${MQTT_HOST}`，**不能硬编码** `mosquitto` 或 `127.0.0.1`。

**根因**：host 网络模式无 Docker DNS，不能解析服务名 `mosquitto`；bridge 模式不能用 `127.0.0.1`（那是容器自己）。靠环境变量 `MQTT_HOST` 切换（host 模式设 127.0.0.1，bridge 设 mosquitto）。

**违反后果**：迁移到不同网络模式后连不上 broker，audio 不发心跳。**测试已覆盖**（`test_mqtt_host_uses_env_placeholder`）。

---

## 6. scripts/ —— 部署脚本约束

### 6.1 Frigate 集成不入库，靠脚本安装

**约束**：`config/homeassistant/custom_components/frigate/` 被 `.gitignore` 排除，不入库。HA 迁移/重建后用 `scripts/install_ha_frigate_integration.sh` 重新安装。

**根因**：第三方集成是外部代码，入库会与上游脱节、增加维护负担。脚本动态下载最新版。

### 6.2 init_ha_*.sh 脚本需 HA 长期访问令牌

**约束**：`init_ha_mqtt.sh` / `init_ha_frigate.sh` 需要 HA 长期访问令牌（交互输入，不进 shell history）。令牌获取方式见脚本注释。

---

## 7. 时区统一

**约束**：所有容器的 `TZ` 统一设 `Asia/Tokyo`（或部署地时区），与宿主机一致。位置：
- `docker-compose.yml`：mosquitto / homeassistant 的 `TZ=${TZ:-Asia/Tokyo}`
- `services/audio-cry-detect/Dockerfile`：`ENV TZ=Asia/Tokyo`
- `.env` / `.env.example`：`TZ=Asia/Tokyo`

**根因**：`TZ` 环境变量会覆盖 `/etc/localtime` 挂载，两者不一致时日志时间戳错乱。

**违反后果**：容器间时间戳不一致，心跳时序排查困难（曾出现容器 CST vs 宿主 JST 差 1 小时的混淆）。

---

## 8. 双机部署（基础设施主机 / 推理主机分离）

> 本节约束针对拆分后的部署形态：Frigate + HA + Mosquitto 在「基础设施主机」
> （`docker-compose.infra.yml.example`），feature 服务在「推理主机」
> （`docker-compose.yml`）。两机经局域网 MQTT 通信。

### 8.1 推理主机的 MQTT_HOST 必须填基础设施主机 IP

**位置**：推理主机 `.env` 的 `MQTT_HOST`、`services/audio-cry-detect/config.example.yaml` 的 `mqtt.host`

**约束**：跨机部署时，推理主机的 `MQTT_HOST` **必须填基础设施主机的内网 IP**（如 `192.168.1.x`），**不能**用 `127.0.0.1`（那是推理主机自己，没有 broker）或服务名 `mosquitto`（两机不同 compose，无 Docker DNS）。

**根因**：§5.1 的 host 网络模式约束在跨机下依然成立 —— host 模式无 Docker DNS，`mqtt.host` 只认 IP/主机名。填错会导致 feature 服务连不上 broker → 不发心跳 → HA 侧实体显示 disconnected/unknown（但服务本身不崩，靠 paho 自动重连 + docker restart 兜底）。

**基础设施主机**的 `MQTT_HOST` 仍填 `127.0.0.1`（broker 跑在本地）。

### 8.2 两机必须同局域网且能双向路由

**约束**：推理主机须能同时路由到 ① 摄像头 IP（拉 RTSP）② 基础设施主机 IP（连 MQTT）。基础设施主机须能路由到摄像头 IP（Frigate 拉流）。

**违反后果**：跨机 MQTT 不通 → feature 服务无心跳 → HA 显示全部离线，且 feature 不发 discovery → 业务实体不注册。

**验证**：`scripts/healthcheck.sh` 的第 1 步（Mosquitto 端口可达）在推理主机上即跨机连通性探测；第 2 步只查本机 feature 容器。

### 8.3 拆分边界：feature 服务与 Frigate/HA 之间无直接调用

**约束**：保持 feature 服务**仅经 MQTT** 与基础设施侧通信。**禁止**在 feature 服务源码里新增对 Frigate REST（:5000）、HA REST（:8123）、go2rtc（:8554/:8555）的直接 HTTP 调用 —— 这会引入跨机网络依赖，破坏拆分的解耦前提。

**根因**：当前拆分成立的依据就是 `services/*/src` 零处引用 Frigate/HA。一旦引入直接调用，feature 服务就隐式依赖基础设施主机在线，且两机 IP 变动会连带改 feature 配置，丧失独立部署能力。

**需要传数据给 Frigate/HA 时**：走 MQTT topic（见 `services/shared/mqtt_contract.py`），让 HA 侧订阅。新增 topic 须同步更新本契约文件。

### 8.4 docker-compose 文件职责不可混淆

**约束**：
- `docker-compose.yml`：**只放 feature 服务**（audio-cry-detect / anti-suffocation）。不要把 mosquitto/frigate/HA 加回来。
- `docker-compose.infra.yml.example`：**只放基础设施**（mosquitto/frigate/HA）。不要把 feature 服务加进来。

**违反后果**：两边重复定义同名 `container_name`（`babymonitor-mosquitto` 等）会端口/容器名冲突；拆分意义丧失。

---

## 改动检查清单（给 AI Agent）

修改以下文件时，重新通读本文件对应章节：

| 改了什么 | 必读章节 |
|---------|---------|
| docker-compose.yml 的网络/端口/healthcheck | §1、§8 |
| docker-compose.infra.yml.example 的网络/端口 | §1、§8 |
| audio 的 Dockerfile | §2 |
| frigate 的 config.yml | §3 |
| HA 的 configuration.yaml | §4 |
| audio 的 config.example.yaml | §5 |
| scripts/ 下的部署脚本 | §6 |
| 任何涉及时区的配置 | §7 |
| feature 服务源码引入新外部依赖 | §8.3 |
| .env 的 MQTT_HOST | §5.1、§8.1 |

**提交前自检**：改动是否违反上述任一约束？如果违反了，是否有充分理由 + 更新了本文件说明？
