# BabyMonitor 婴儿辅助监控分析服务

> ⚠️ **安全免责声明：本项目不是医疗器械，不是婴儿猝死综合征（SIDS）预防设备，也不能替代医用级生理监护仪。**
> 家用摄像头、模型、网络、电源和主机都可能失效，系统存在误报与漏报风险。请勿将其作为婴幼儿唯一监护手段，并始终遵循专业机构发布的安全睡眠建议。

BabyMonitor 从摄像头 RTSP 音频流做本地哭声分析，并把状态通过 MQTT 发布给已有的 Home Assistant。Home Assistant、Mosquitto 和 Frigate 都是用户手动管理的**外部系统**；本仓库不安装、初始化或修改它们。

## 当前实现状态

| 能力 | 状态 | 说明 |
|---|---|---|
| 音频哭声分析 | 已实现、当前部署 | FFmpeg 拉取音频，YAMNet/OpenVINO 推理，滑动窗口平滑，通过 MQTT 发布状态、事件与诊断数据 |
| Home Assistant 实体 | 已实现 | 服务连接 broker 后发布 retained MQTT Discovery 配置，HA 自动创建实体 |
| CPU 部署 | 默认 | 基础 Compose 不挂载 GPU 设备，模型后端默认使用 CPU |
| WSL GPU | 可选 override | 仅在明确需要并具备对应设备时叠加 `docker-compose.wsl-gpu.yml.example` |
| 视频防窒息分析 | V2 scaffold | 只有可测试的报警 FSM 与模块骨架；没有可用模型，也没有运行中的视频分析管道 |

仓库当前的 `docker-compose.yml` **只启动 `audio-cry-detect`**。不要把 V2 scaffold 当作已实现的安全能力。

当前生产音频源每收满 **0.96 秒** PCM 才回调一次，片段之间是 **non-overlap**。配置中的 `hop_seconds: 0.48` 目前只用于平滑窗口容量计算，不控制音频源步长；默认进入 crying 需要 6 个连续高置信片段，因此按实际回调节奏约为 **5.76 秒**，不是 2.9 秒。

## 边界与数据流

```text
camera audio RTSP ──► BabyMonitor audio analysis ──► external MQTT broker
                                                        │
                                                        └──► external Home Assistant
                                                             MQTT Discovery + state

camera RTSP ──► external Frigate（独立配置，与 BabyMonitor 无直接调用）
```

BabyMonitor 只拥有摄像头输入、分析逻辑、MQTT 契约、Discovery 发布和自身容器。broker 用户、ACL、证书、HA 自动化/通知、Frigate 摄像头与录像配置均由操作者在外部系统中管理。最小人工配置见 [外部集成指南](docs/EXTERNAL_INTEGRATION.md)，内部设计见 [技术设计](docs/DESIGN.md)。

## 快速开始

前提：Docker Compose v2；摄像头音频 RTSP 地址可达；已有 MQTT broker；已有 Home Assistant MQTT 集成且启用了 Discovery。

1. 复制环境配置并填写实际值：

   ```bash
   cp .env.example .env
   ```

   `.env` 至少需要有效的 `CAMERA_ID`、`CAMERA_AUDIO_RTSP_URL`、`MQTT_HOST`、`MQTT_USERNAME` 和 `MQTT_PASSWORD`。不要提交包含凭据的 `.env`。Compose 的 `env_file` 默认读取 `.env`；自动验证可用 `BABYMONITOR_ENV_FILE` 显式选择其他文件，不需要创建或读取 ignored `.env`。

2. 获取 YAMNet 模型与标签。先把兼容的 Qualcomm `YamNet.onnx` 放到约定路径，再从 TensorFlow 官方 class map 生成一行一个 `display_name` 的标签文件：

   ```bash
   cp <downloaded-YamNet.onnx> models/yamnet/yamnet.onnx
   curl -L --fail --silent --show-error \
     https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_class_map.csv \
     -o models/yamnet/yamnet_class_map.csv
   python - <<'PY'
   import csv
   from pathlib import Path

   source = Path("models/yamnet/yamnet_class_map.csv")
   target = Path("models/yamnet/yamnet_labels.txt")
   with source.open(encoding="utf-8", newline="") as stream:
       labels = [row["display_name"] for row in csv.DictReader(stream)]
   assert len(labels) == 521, f"expected 521 labels, got {len(labels)}"
   target.write_text("\n".join(labels) + "\n", encoding="utf-8")
   PY
   ```

   默认使用 Qualcomm mel 输入版；来源、输入形状和波形版转换方法见 [模型说明](models/yamnet/README.md)。模型权重不入库。

3. 启动当前音频分析服务：

   ```bash
   docker compose up -d
   ```

4. 在 Home Assistant 中确认同一 MQTT 设备下自动出现哭声、服务可用性、处理健康、最新置信度和最近推理时间实体。它们来自 MQTT Discovery，无需手写实体 YAML；实际 `entity_id` 由 HA 决定，项目不假定固定名称。

仅渲染并验证 Compose（不启动服务、不连接真实 broker/HA）时，可以直接使用仓库示例环境文件：

```bash
BABYMONITOR_ENV_FILE=.env.example docker compose -f docker-compose.yml config -q
BABYMONITOR_ENV_FILE=.env.example docker compose \
  -f docker-compose.yml -f docker-compose.wsl-gpu.yml.example config -q
```

查看服务状态：

```bash
docker compose ps
docker compose logs -f audio-cry-detect
bash scripts/healthcheck.sh
```

`healthcheck.sh` 只检查 BabyMonitor 自有容器，不监控外部 broker、HA、Frigate 或其宿主机。

容器 `HEALTHCHECK` 检查 `/tmp/babymonitor-mqtt-ready`，因此 container health 表示 **MQTT readiness**：只有完整发布 Discovery、`online` availability 和当前 crying state 后才会 healthy。容器启动有 60 秒启动宽限，供配置、模型和首次 broker 连接初始化；宽限后 broker 仍不可达时，进程会继续自动重连，但容器保持 `unhealthy`。这不等同于音频/推理 health entity。

## 环境变量

`.env.example` 是外部连接的唯一部署契约：

| 变量 | 必需 | 用途 |
|---|---:|---|
| `CAMERA_ID` | 是 | 稳定的小写摄像头标识，用于 MQTT topic 与 Discovery unique ID |
| `CAMERA_AUDIO_RTSP_URL` | 是 | 含音频的 RTSP 输入，可按摄像头要求携带凭据 |
| `MQTT_HOST` | 是 | 外部 broker 的可解析主机名或地址 |
| `MQTT_PORT` | 否 | broker 端口，默认 `1883` |
| `MQTT_USERNAME` | 是 | BabyMonitor 发布账户 |
| `MQTT_PASSWORD` | 是 | 发布账户密码 |
| `MQTT_TLS` | 否 | 是否启用 TLS，默认 `false` |
| `MQTT_CA_CERT` | 条件必需 | 私有 CA 场景下、容器内可读的证书路径 |
| `MQTT_DISCOVERY_PREFIX` | 否 | HA Discovery 前缀，默认 `homeassistant`；不得包含 MQTT wildcard `+`、`#` 或 NUL |
| `MQTT_TOPIC_PREFIX` | 否 | 业务 topic 前缀，默认 `babymonitor`；不得包含 MQTT wildcard `+`、`#` 或 NUL |
| `TZ` | 否 | 容器时区，示例为 `Asia/Tokyo` |

必需外部值缺失或为空、任一受支持外部变量仍含未展开占位符，或者端口、布尔值、camera ID 非法时，服务会在建立模型/网络管道前失败。算法 YAML 中其他未展开字符串不在这项启动验证的保证范围内。算法、音频窗口和模型后端参数继续由 `services/audio-cry-detect/config.example.yaml` 管理。

### 私有 CA 挂载

`MQTT_CA_CERT` 必须是**容器内路径**。基础 Compose 不会自动挂载宿主机 CA。使用私有 CA 时，在本地创建一个小 override（例如 `docker-compose.ca.yml`）：

```yaml
services:
  audio-cry-detect:
    volumes:
      - type: bind
        source: <host-ca-path>
        target: /run/secrets/mqtt-ca.crt
        read_only: true
```

然后在 `.env` 中设置同一个容器内路径，并叠加 override：

```dotenv
MQTT_TLS=true
MQTT_CA_CERT=/run/secrets/mqtt-ca.crt
```

```bash
docker compose -f docker-compose.yml -f docker-compose.ca.yml up -d
```

## CPU 与可选 WSL GPU

默认路径适用于普通 CPU Linux 主机：

```bash
docker compose up -d
```

只有在 WSL 已提供 `/dev/dxg` 和对应驱动库、并且你已把模型设备设置为 `GPU` 时，才叠加可选 override：

```bash
docker compose -f docker-compose.yml -f docker-compose.wsl-gpu.yml.example up -d
```

该 override 不是默认部署要求；对当前轻量音频模型，CPU 通常更简单。

## MQTT 行为摘要

- Discovery 与 availability 为 retained；availability 使用 LWT 区分进程在线/离线。
- crying Discovery object 为 `{service}_crying`，unique ID 为 `{camera_id}_{service}_crying`。升级时服务会在**当前 configured Discovery prefix** 下清理旧 `{camera_id}/crying/config` 和 `bm/{service}_health/config`，再发布新身份。若历史配置位于固定 `homeassistant` 而当前使用自定义 prefix，需由 broker 管理员一次性清理；已有 HA 安装还应核对旧 crying/health 的 entity registry 和自动化。
- crying 状态为 retained，哭声进入事件为 non-retained。
- health 与 stats 每 15 秒发布且不 retained。推理停止但 health loop 仍运行时会持续发布 `degraded`；只有 health 报告本身停止 60 秒，HA health 实体才因 `expire_after` 变 unavailable。
- 重连会重发 Discovery、availability 与当前内存状态，不主动生成新的哭声 event；但 MQTT QoS 1 是 at-least-once，连接中断等情况下消息仍可能重复，消费方应按业务需要去重。

完整 topic、payload 与实体映射见 [技术设计](docs/DESIGN.md)。通知目标、看板和自动化是每个 HA 安装自己的配置，本项目不提供固定实体或通知服务名。

## 测试

```bash
uv run --extra dev pytest -q
uv run --extra dev pytest --collect-only -q
```

测试范围与真实 e2e 依赖说明见 [测试说明](tests/README.md)。

## 许可与免责

本项目仅供学习与个人家庭辅助使用，不提供任何明示或暗示的担保。作者不对因使用、误用、误报、漏报或系统不可用造成的损失承担责任。**不得将本项目作为生命安全保障依赖。**
