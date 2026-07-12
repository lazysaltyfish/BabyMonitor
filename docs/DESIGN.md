# BabyMonitor 技术设计

| 字段 | 内容 |
|---|---|
| 文档版本 | v2.0 |
| 修订日期 | 2026-07-12 |
| 当前交付 | 音频哭声分析 |
| 后续方向 | V2 视频防窒息 scaffold |

## 0. 安全免责声明

> **BabyMonitor 不是医疗器械，不是婴儿猝死综合征（SIDS）预防设备，也不能替代医用级生理监护仪。**
>
> 家用摄像头、AI 模型、网络、电源、broker 和主机均可能失效；任何检测都有误报和漏报。本系统只能作为辅助提醒工具，不承诺覆盖危险情况，也不得作为婴幼儿唯一监护手段。监护人应遵循专业机构发布的安全睡眠建议，并为关键设备配置与风险相称的人工检查和独立保障。

该声明必须保留在 README、操作文档和服务启动日志中。V2 scaffold 不得被描述为可用的防窒息能力。

## 1. 范围与所有权边界

BabyMonitor 是分析与 MQTT 输出项目，不是家庭自动化或 NVR 发行版。

| BabyMonitor 拥有 | 操作者在外部系统中拥有 |
|---|---|
| 摄像头 RTSP 输入 | 摄像头账户、网络路由和防火墙 |
| 音频预处理、模型推理与状态平滑 | Mosquitto 安装、监听器、账户、ACL、证书和持久化 |
| MQTT 客户端、topic/payload 契约和重连行为 | Home Assistant 安装、MQTT 集成、看板、自动化与通知目标 |
| retained MQTT Discovery 发布 | Frigate 安装、摄像头、区域、录像与升级 |
| 服务 availability、health、state、event 和 diagnostics | 外部主机、电源、broker、HA 与 Frigate 的监控 |
| 分析容器、模型挂载、测试和项目文档 | 任何外部系统的备份与恢复 |

由此得到以下约束：

- 仓库 Compose 只编排 BabyMonitor 分析服务。
- BabyMonitor 不创建、安装或修改 Mosquitto、HA 或 Frigate。
- 分析运行时不直接调用 HA、Frigate 或视频转发服务。
- 所有外部地址与凭据只在部署时通过环境变量提供，不假定固定主机名、固定局域网地址或本机回环地址。
- HA 实体通过 MQTT Discovery 自动建立；项目不提供实体 YAML，不绑定固定 `entity_id`、通知目标、看板或自动化。

## 2. 组件与数据流

当前运行拓扑：

```text
camera audio RTSP
        │
        ▼
FFmpeg persistent process ──► PCM 16 kHz mono S16
        │
        ▼
0.96 s non-overlap chunks ──► mel frontend ──► YAMNet inference
        │
        ▼
cry-class confidence ──► sliding-window smoothing ──► MQTT client
                                                        │
                                                        ▼
                                                external broker
                                                        │
                                                        ▼
                                             external HA MQTT integration
```

组件职责：

- `audio_source.py`：维护 FFmpeg 子进程、输出固定格式 PCM、断线退避重连并报告流状态。
- `mel_frontend.py`：把 PCM 转为 Qualcomm YAMNet 所需的 log-mel 输入。
- `yamnet_inference.py` 与 `backends/`：装载模型、执行 OpenVINO 或 ONNX Runtime 后端并聚合哭声相关类别置信度。
- `smoothing.py`：在多帧上做进入/退出防抖，只在状态翻转时通知业务发布逻辑。
- `health.py`：合并 RTSP 流状态、推理新鲜度、置信度和最近推理时间。
- `mqtt_client.py`：发布 Discovery、availability、crying state/event、health 和 stats。
- `services/shared/mqtt_contract.py`：统一生成 topic 和通用 payload，避免运行时代码散落外部系统假设。

Frigate 可独立消费同一摄像头流，但不在这条链路中，也不与 BabyMonitor 交换 URL、帧缓存、数据库或控制请求。

## 3. 环境配置契约

部署连接值来自 `.env`；`.env.example` 是受支持变量的清单。音频窗口、模型路径、后端和阈值属于本地算法配置，保留在 `services/audio-cry-detect/config.example.yaml`。

| 变量 | 必需 | 默认 | 语义与验证 |
|---|---:|---|---|
| `CAMERA_ID` | 是 | 无 | 只允许小写字母、数字、下划线和连字符；用于 topic 与 unique ID |
| `CAMERA_AUDIO_RTSP_URL` | 是 | 无 | 音频 RTSP 输入；可能包含摄像头凭据，不得记录到日志 |
| `MQTT_HOST` | 是 | 无 | 外部 broker 的部署时地址 |
| `MQTT_PORT` | 否 | `1883` | 必须为 `1..65535` 的整数 |
| `MQTT_USERNAME` | 是 | 无 | BabyMonitor 发布账户 |
| `MQTT_PASSWORD` | 是 | 无 | 发布账户密码，不得记录到日志 |
| `MQTT_TLS` | 否 | `false` | 接受标准真假布尔写法 |
| `MQTT_CA_CERT` | 条件必需 | 空 | 私有 CA 场景中容器内可读的证书路径；空值使用系统信任库 |
| `MQTT_DISCOVERY_PREFIX` | 否 | `homeassistant` | Discovery topic 前缀，移除首尾斜线后不得为空，且不得含 MQTT wildcard `+`、`#` 或 NUL |
| `MQTT_TOPIC_PREFIX` | 否 | `babymonitor` | 业务 topic 前缀，移除首尾斜线后不得为空，且不得含 MQTT wildcard `+`、`#` 或 NUL |
| `TZ` | 否 | `Asia/Tokyo` | 容器日志时区 |

服务在装载模型和连接外部系统前解析外部值。必需外部值缺失或为空、任一受支持外部变量仍含未展开占位符，以及非法端口、非法布尔值或不安全的 `CAMERA_ID`，会使启动失败，并只报告变量名与验证原因。算法 YAML 的递归替换会保留未定义占位符；这项启动验证只保证拒绝外部环境契约中的未展开字符串。

`MQTT_CA_CERT` 传给容器内的 MQTT 客户端，因此必须填写**容器内路径**。基础 Compose 不会自动挂载宿主机 CA。私有 CA 部署需由操作者创建本地 override，例如：

```yaml
services:
  audio-cry-detect:
    volumes:
      - type: bind
        source: <host-ca-path>
        target: /run/secrets/mqtt-ca.crt
        read_only: true
```

并在 `.env` 中启用 TLS、引用相同的容器内目标：

```dotenv
MQTT_TLS=true
MQTT_CA_CERT=/run/secrets/mqtt-ca.crt
```

启动时显式叠加该文件，例如 `docker compose -f docker-compose.yml -f docker-compose.ca.yml up -d`。override 由部署者管理，不属于基础 Compose。

## 4. MQTT 输出契约

设：

- `{topic_prefix}` = `MQTT_TOPIC_PREFIX`
- `{discovery_prefix}` = `MQTT_DISCOVERY_PREFIX`
- `{camera_id}` = `CAMERA_ID`
- `{service}` = `audio-cry-detect`

### 4.1 业务 topics

| Topic 模式 | 内容 | Retain | 发布时机 |
|---|---|---:|---|
| `{topic_prefix}/{camera_id}/availability/{service}` | `online` / `offline` | 是 | 连接成功、正常停止；异常中断由 LWT 发 `offline` |
| `{topic_prefix}/{camera_id}/health/{service}` | `healthy` / `degraded` / `disconnected` 及流诊断 | 否 | 每 15 秒 |
| `{topic_prefix}/{camera_id}/stats/{service}` | 最新置信度、最近推理时间 | 否 | 与 health 同步每 15 秒 |
| `{topic_prefix}/{camera_id}/status/crying` | 当前 `on` / `off` 状态、时间戳和可选置信度 | 是 | 首次连接、状态翻转、重连 |
| `{topic_prefix}/{camera_id}/event/crying` | 进入 crying 时的事件快照 | 否 | 仅 `off → on` 业务翻转 |

除 availability 的纯字符串外，业务 payload 使用 JSON。通用字段为 `camera_id`、`service`、`value`、`metadata` 和 `timestamp`；存在置信度时加 `confidence`。stats 使用同一身份与时间字段，并携带 `latest_confidence` 和 `last_inference_at`。

状态与事件必须分离：新订阅者需要 retained 当前状态，但旧事件不能在重连时重放。health 与 availability 也必须分离：MQTT 在线不等于流和推理健康，generic `online` 心跳不得覆盖处理状态。

### 4.2 MQTT Discovery 与实体映射

Discovery topic 形状为：

```text
{discovery_prefix}/{component}/{camera_id}/{entity_key}/config
```

配置 payload 全部 retained。当前音频服务发布五个实体定义：

| `component` / `entity_key` | 数据来源 | HA 语义 |
|---|---|---|
| `binary_sensor` / `{service}_crying` | `status/crying` | 哭声业务状态，带服务 availability |
| `binary_sensor` / `{service}_availability` | `availability/{service}` | 连接诊断 |
| `sensor` / `{service}_health` | `health/{service}` | 处理健康诊断，60 秒无消息后过期 |
| `sensor` / `{service}_confidence` | `stats/{service}` | 最近置信度诊断 |
| `sensor` / `{service}_last_inference` | `stats/{service}` | 最近推理时间诊断 |

crying 的 Discovery object 为 `{service}_crying`，`uniq_id` 为 `{camera_id}_{service}_crying`；其余四个诊断实体使用 `{camera_id}_{service}_{entity_key}`。因此同一 camera 下的不同服务不会争用 crying Discovery identity。HA 最终分配的 `entity_id` 属于外部安装，文档和运行时都不依赖它。

这是从 legacy crying object `crying` / unique ID `{camera_id}_crying`，以及旧 `bm/{service}_health` health identity 的迁移。每次启动或重连时，服务只在当前 configured Discovery prefix 下发布空 retained payload 作为 tombstone，再发布新的 service-scoped 配置。默认 prefix 为 `homeassistant` 时会自然清理固定历史 topic；当前使用自定义 prefix 时，遗留在固定 `homeassistant` 下的 crying/health 配置由管理员一次性清理。升级已有 HA 安装后，操作者必须核对 entity registry，并检查自动化是否仍引用旧实体身份。

### 4.3 连接与重连顺序

MQTT 连接成功后按以下顺序执行：

1. 清理 legacy crying Discovery retained 配置，再发布五个 retained Discovery 配置；
2. 发布 retained `online` availability；
3. 发布 retained 当前 crying 状态。首次进程启动时当前值为 `off`，避免实体长期 `unknown`；重连时保留进程内最新值；
4. 正常推理过程中只在平滑状态翻转时更新业务状态，进入 crying 时额外发 non-retained event；
5. 健康线程独立每 15 秒发布 non-retained health 与 stats。

客户端 ID 由 camera 与 service 派生。连接失败由 MQTT 客户端自动退避重连；Discovery 或上线状态发布失败会记录错误，且不得错误宣称业务状态已上线。

MQTT 客户端生命周期为 `NEW → STARTED → ONLINE → STOPPING → STOPPED`。完整 connect 序列与 stop 串行；进入 `STOPPING` 后 callback 不再发布。只有 Discovery、`online` availability 与当前 state 全部成功排队后才创建 `/tmp/babymonitor-mqtt-ready`，main 在读取配置或构造模型前也会先删除可能由旧进程留下的 marker；disconnect、connect failure 和 stop 同样删除它。容器 `HEALTHCHECK` 以该文件表达 **MQTT readiness**，并提供 60 秒启动宽限；宽限后 broker 持续不可达时进程继续自动重连，但 container health 为 `unhealthy`。

## 5. Availability、health 与故障语义

availability 回答“MQTT 客户端进程是否仍连接”，health 回答“摄像头音频与推理是否正常工作”。两者不可合并。

HealthMonitor 的优先级为：

1. 流状态为 `disconnected` → health `disconnected`；
2. 流不是 `healthy` → health `degraded`；
3. 最近推理不存在或超过 10 秒 → health `degraded`；
4. 其他情况 → health `healthy`。

HA health Discovery 配置引用独立 availability topic，并设置 `expire_after: 60`。进程异常退出时 LWT 能迅速显示 availability 离线。推理停止但 health loop 仍运行时，它会继续每 15 秒发布 `degraded`，所以 health 实体不会仅因推理 stale 自动过期；只有 health 报告本身停止 60 秒，HA health 实体才因 `expire_after` 变为 unavailable。BabyMonitor 不声称能检测外部 HA、Frigate、broker 宿主机、电源或最终通知是否送达。

## 6. 当前音频管道与限制

### 6.1 实现

- FFmpeg 通过 TCP 拉取 RTSP 音频并输出 16 kHz、单声道、S16LE PCM。
- `audio_source.py` 每收满 0.96 秒 PCM 形成一个 **non-overlap** 片段并同步回调，没有生产级 0.48 秒 overlap。
- 默认 Qualcomm YAMNet mel 输入版，log-mel 形状为 `(1, 1, 96, 64)`。
- 默认后端为 OpenVINO、设备为 CPU；也支持 ONNX Runtime，或在显式配置与可用设备下请求 GPU。
- 目标类别是 `Crying, sobbing`、`Screaming`、`Wail, moan`，取相关类别最大置信度。
- 配置中的 `hop_seconds: 0.48` 目前只用于平滑窗口容量 `window_sec / hop_seconds`，不控制 `audio_source.py` 的生产回调频率。平滑器默认要求 6 个连续高置信片段进入 crying，按实际 0.96 秒 non-overlap 回调约需 5.76 秒；配置名保留不代表真实 hop 已实现。
- 平滑器要求持续低置信一段时间才退出。具体阈值以版本控制中的音频配置为准，本次文档修正不改变阈值。
- RTSP 断线会退避重连；单帧推理异常只跳过该帧并记录错误。

### 6.2 已知限制

- YAMNet 是通用音频分类模型，不是临床哭声判断器；背景电视、人声、宠物或压缩噪声可能造成误报，远距离、低音量或音轨中断可能漏报。
- 模型权重不入库，操作者必须取得兼容的 ONNX 文件和 521 类标签文件。
- 摄像头 RTSP 实现和音频编码差异会影响稳定性；当前容器通过 FFmpeg 转码，但不能保证兼容所有设备。
- retained 状态提高新订阅者可见性，不代表消息一定被人看到，也不替代独立监护。
- 基础 Compose 只验证当前音频路径；没有 HA 自动化、通知送达或 Frigate 录像的项目内端到端测试。

## 7. V2 anti-suffocation scaffold

`services/anti-suffocation/` 是未来视频分析的研究与接口骨架，不在基础 Compose 中部署。

当前事实：

- `alarm_fsm.py` 有可执行单元测试，表示持续危险、清除与 unknown 复位状态转换；
- `main.py` 只打印占位状态，不进入视频推理循环；
- 帧源、模型推理、姿态分类、MQTT 客户端和健康监控仍含占位或未实现路径；
- 仓库没有可投入使用的防窒息模型，`covered` 等视觉标签也没有经真实场景证明；
- 因此当前版本不能发布 pose 或 suffocation 实体，也不能对防窒息能力作可靠性声明。

未来实现必须复用第 3 节的环境边界和第 4 节的 MQTT 语义：视频 RTSP 与 broker 参数来自环境，topic/discovery 前缀可配置，availability/health/status/event 分离，不增加对 HA 或 Frigate 的直接调用。研究、数据、模型和验收要求见 [V2 服务说明](../services/anti-suffocation/README.md)。

## 8. 部署形态

`docker-compose.yml` 是 CPU-only 基础部署，只包含 `audio-cry-detect`。它挂载 YAMNet 模型目录、本地算法配置和可选音频片段数据卷，不挂载外部系统配置。

`docker-compose.wsl-gpu.yml.example` 是可选叠加层，只为明确具备 WSL GPU 设备和驱动库的环境提供挂载。使用它仍需把模型设备显式设为 `GPU`；它不改变外部系统边界，也不是默认启动条件。

## 9. 测试与验收

### 9.1 自动化测试范围

- 环境变量必需值、默认值、TLS、端口、prefix 与 `CAMERA_ID` 验证；
- FFmpeg 命令、分片、断线重连与流状态；
- mel 语义、后端选择与模型输出聚合；
- crying 平滑进入/退出；
- MQTT topic、payload、QoS/retain、LWT、Discovery、首次状态与重连行为；
- availability、health、stats 的分离与过期配置；
- V2 AlarmFSM（只证明 FSM，不证明视频检测）；
- 仓库不包含外部基础设施资产、运行时直连或基础 Compose GPU 依赖；
- 真实音频 fixture 与可选真实模型推理测试，依赖缺失时明确 skip。

运行：

```bash
uv run --extra dev pytest -q
uv run --extra dev pytest --collect-only -q
```

### 9.2 当前音频交付验收

1. `.env` 中的摄像头与 broker 值通过启动验证，且日志不打印凭据；
2. CPU-only `docker compose up -d` 能启动音频服务；
3. 有效音频流能够持续产生推理和每 15 秒 health/stats；
4. 同一 broker 上、开启 Discovery 的 HA 自动建立五类音频实体；
5. 进程停止或异常断开能使 availability 变为 offline；流断开或推理过期能反映为 health 降级；
6. crying 状态 retained、进入事件 non-retained，重连不制造重复事件；
7. 完整 pytest 与 repository boundary tests 通过；缺少外置模型依赖的 e2e 只允许明确 skip，不得被报告为已验证。

验收不包括 HA 通知、看板、自动化、Frigate 录像或外部主机容灾；这些属于操作者环境。
