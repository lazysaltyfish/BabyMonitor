# 宝宝安全健康智能监控系统（Intel 平台）技术设计文档

| 字段 | 内容 |
|---|---|
| 文档版本 | v1.1（修订版） |
| 修订日期 | 2026-07-07 |
| 文档状态 | 可用于开发落地 |
| 目标读者 | 架构师、实施 Agent、运维人员 |
| 上一版本问题 | 见 §14《v1.0 → v1.1 修订记录》 |

---

## ⚠️ 0. 安全免责声明（必读，不可移除）

> **本系统不是医疗器械，不是婴儿猝死综合征（SIDS）预防设备，也不能替代医用级生理监护仪（如血氧/心率监护）。**
>
> 本系统基于家用摄像头与开源 AI 模型构建，**存在不可避免的漏报风险**：模型可能无法识别俯卧、口鼻被遮挡等危险姿态，硬件、网络、电源任一环节故障都可能导致静默失效。
>
> - 本系统定位为 **辅助提醒工具**，旨在「尽可能」提醒监护人，**不承诺 100% 覆盖任何危险情况**。
> - 不得作为婴幼儿唯一监护手段，监护人应遵守儿科权威机构（AAP 等）发布的婴儿安全睡眠指南：仰卧睡眠、硬质床垫、无松软寝具。
> - 任何 UI、用户手册、启动界面必须显著展示本声明。
> - 商用分发须咨询产品/法律顾问评估责任。

实施时，**所有用户可见界面（HA 看板、App、启动日志）都必须固化输出本声明**（看板实现见 §5.3.3）。

---

## 1. 项目概述与目标

利用现有的支持 RTSP/ONVIF 协议的家庭摄像头，搭建一套**私有化、低延迟、容灾优先**的婴儿安全与健康状态辅助监控系统。系统采用「流媒体底座 + AI 分析微服务 + 智能家居大脑」的解耦架构。

### 1.1 设计原则

1. **失效即告警（Fail-loud）**：宁可误报，不可静默失效。任何服务/网络/电源故障必须被探测并报警，绝不静默。
2. **检测与报警解耦**：检测到危险后，必须有 ≥2 条物理上独立的报警通道。
3. **AI 用于「增敏」而非「保险」**：AI 提升提醒质量，但不承担生命安全责任。
4. **安全场景与省电场景分离**：防窒息等静态致命状态检测**不走 Motion 门控**，独立周期推理。
5. **量化可测**：所有性能/准确率指标必须给出测量方法，禁止拍脑袋。
6. **隐私优先**：音视频数据不出内网；禁止公网暴露；强制鉴权。

### 1.2 阶段目标

| 阶段 | 目标 | 验收 |
|---|---|---|
| **MVP** | CPU 拉流低延迟展示；CPU 声音啼哭检测；婴儿床 ROI 动态事件检测；HA 看板与手机预览；本地物理报警器；心跳看门狗 | 见 §10.2 |
| **V2** | iGPU 硬解卸载；OpenVINO 独立微服务做睡姿/遮挡周期推理；全家智能联动；模型评测与调参 | 见 §10.3 |

---

## 2. 系统架构设计

全容器化（Docker Compose）微服务，所有服务部署在同一台 Intel x86 宿主机上。

### 2.1 拓扑结构（v1.1 修订要点：Frigate 与防窒息推理分离）

```
[ 摄像头 (RTSP/ONVIF, 视频流 + 音频流) ]
        │
        ├─────────────── 视频 ──────────────┐
        │                                   ▼
        │                          [ Frigate NVR ]
        │                  硬解(QSV/VAAPI) / Motion(ROI) /
        │                  录像 / go2rtc(WebRTC)
        │                          │ (省电事件: 在床/翻身)
        │                          ▼
        │                   ┌─── [ Mosquitto MQTT Broker ] ───┐
        │                   │      (鉴权 + TLS)               │
        ├── 音频 ──► [ 音频分析微服务 ]  ─────────────────►  │
        │            (FFmpeg PCM + YAMNet/ONNX,              │
        │             滑动窗口平滑)                          │
        │                                                   ▼
        └── 视频(V2) ► [ 防窒息推理微服务 ]  ───────────► [ Home Assistant ]
                     (OpenVINO + 自训 YOLO,               MQTT Discovery
                      周期推理, 10s 持续FSM,            看板 / 自动化 / 推送
                      **不**走Motion门控)                     │
                                                            ▼
                                              ┌─────────────────────────┐
                                              │  报警通道（容灾优先）   │
                                              │ T1: HA 手机推送        │
                                              │ T2: 本地物理蜂鸣器     │
                                              │ T3: 宿主机看门狗       │
                                              └─────────────────────────┘
```

**关键修订说明**：
- Frigate 退回本职：**只做 NVR/解码/Motion/录像/go2rtc**，不再内嵌防窒息模型。
- 防窒息走**独立 OpenVINO 推理微服务**（V2），独立拉流、周期推理，与 Motion 解耦。理由见 §14.3。
- 新增**报警容灾通道层**（§5.4），这是 v1.0 完全缺失、却最关键的一环。

### 2.2 核心组件技术栈

| 组件 | 选型 | 版本约束 |
|---|---|---|
| 宿主机 OS | **Debian 12**（首选，HA Supervised 官方支持）/ Ubuntu 24.04 LTS（备选，需用 HA Container） | 见 §5.4.1 |
| 控制中心 | Home Assistant **Supervised**（Debian）或 **Container**（Ubuntu） | 最新稳定版 |
| 消息中间件 | Eclipse Mosquitto | ≥2.0，强制鉴权 + 可选 TLS |
| 视频 NVR | Frigate（Intel Docker 镜像 `ghcr.io/blakeblackshear/frigate`） | ≥0.13 |
| AI 推理引擎（V2） | Intel OpenVINO Toolkit（推理微服务内） | ≥2024.0 |
| 音频分析微服务 | 自研 Python（可切换后端：OpenVINO 原生 / ONNX Runtime） | 见 §5.3 |
| 防窒息推理微服务（V2） | 自研 Python（OpenVINO Python API） | 见 §6 |
| 报警硬件 | 智能插座 + 蜂鸣器 / Zigbee 蜂鸣器 | 见 §8 |

### 2.3 项目代码结构（实施 Agent 据此创建）

```
BabyMonitor/
├── README.md
├── docs/
│   └── DESIGN.md                      # 本文档
├── docker-compose.yml                 # 编排所有服务（MVP 全量，V2 条件启用）
├── docker-compose.override.yml.example
├── .env.example                       # 所有可配置项（凭据/路径/参数）
├── config/
│   ├── frigate/
│   │   └── config.yml                 # Frigate 配置（含 ROI、Motion、go2rtc）
│   ├── mosquitto/
│   │   ├── mosquitto.conf             # 强制鉴权
│   │   └── passwords.template         # mosquitto_passwd 模板
│   └── homeassistant/                 # HA 配置卷（自动化、看板、安全免责）
│       ├── configuration.yaml
│       ├── automations.yaml
│       ├── dashboards/
│       └── www/disclaimer.md
├── services/
│   ├── audio-cry-detect/              # 音频哭声检测微服务（MVP）
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   ├── config.example.yaml
│   │   ├── src/
│   │   │   ├── main.py
│   │   │   ├── audio_source.py        # FFmpeg RTSP→PCM 持久连接 + 自动重连
│   │   │   ├── yamnet_inference.py    # ONNX 推理（16kHz/0.96s/每0.48s一帧）
│   │   │   ├── smoothing.py           # 3s 滑动窗口（≥80% 连续）
│   │   │   ├── mqtt_client.py         # MQTT 发布 + LWT + 心跳
│   │   │   ├── health.py              # 健康检查 / watchdog
│   │   │   └── config.py
│   │   └── tests/
│   ├── anti-suffocation/              # 防窒息推理微服务（V2）
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   ├── config.example.yaml
│   │   ├── src/
│   │   │   ├── main.py
│   │   │   ├── frame_source.py        # 独立 RTSP 拉流（不复用 Frigate 缓存）
│   │   │   ├── openvino_inference.py  # OpenVINO Python API + iGPU
│   │   │   ├── pose_classifier.py     # face_up/face_down/covered/unknown
│   │   │   ├── alarm_fsm.py           # 10s 持续状态机（防抖 + 漏报兜底）
│   │   │   ├── mqtt_client.py
│   │   │   ├── health.py
│   │   │   └── config.py
│   │   └── tests/
│   └── shared/
│       └── mqtt_contract.py           # 统一 MQTT topic/常量定义（所有服务共用）
├── models/
│   ├── yamnet/
│   │   ├── yamnet.onnx                # 由 scripts 转换得到
│   │   └── yamnet_labels.txt
│   └── suffocation_openvino/          # V2: .xml + .bin
├── scripts/
│   ├── convert_yamnet_tflite_to_onnx.py
│   ├── gen_mosquitto_passwords.sh
│   ├── healthcheck.sh                 # 全栈健康检查
│   └── backup.sh                      # 配置/录像备份
└── tests/
    └── e2e/                           # 端到端集成测试
```

---

## 3. 数据流与消息契约（MQTT 规范）

所有微服务**共用** `services/shared/mqtt_contract.py` 中的常量，禁止散落硬编码字符串。以下规范是 HA MQTT Discovery 与报警逻辑的契约依据。

### 3.1 Topic 命名规范

```
babymonitor/{camera_id}/status/baby_in_bed     binary_sensor    RETAIN   宝宝是否在床
babymonitor/{camera_id}/status/pose            sensor           RETAIN   face_up|face_down|covered|unknown
babymonitor/{camera_id}/status/crying          binary_sensor    RETAIN   是否啼哭
babymonitor/{camera_id}/event/crying           event            NO       啼哭事件（带时间戳/置信度）
babymonitor/{camera_id}/alarm/suffocation      alarm            RETAIN   CRITICAL 防窒息报警（V2）
babymonitor/{camera_id}/health/{service}       health           NO       心跳：每 15s 一条，含状态 JSON
babymonitor/{camera_id}/stats/{service}        stats            NO       CPU/iGPU/帧率/延迟等遥测（可选）
babymonitor/system/alarm/watchdog              alarm            RETAIN   宿主机/服务看门狗告警
```

约定：
- `camera_id`：小写，不含 `/`，例如 `nursery_cam_01`。
- 心跳每 15s 一条；HA 端配置 60s 未收到心跳即触发看门狗告警（容忍 3 次丢包）。
- `health` 消息携带 Last Will and Testament（LWT）：客户端异常断开时 broker 自动发布 `offline`。

### 3.2 Payload Schema（JSON，统一字段）

```json
{
  "camera_id": "nursery_cam_01",
  "service": "audio-cry-detect",
  "timestamp": "2026-07-07T14:30:00.123+08:00",
  "value": "crying",
  "confidence": 0.92,
  "metadata": { "window_sec": 3, "threshold": 0.80 }
}
```

### 3.3 HA MQTT Discovery 映射

每个 `status/*`、`alarm/*` topic 对应一个 discovery payload（`homeassistant/binary_sensor/{cam}/{entity}/config`），实现自动注册为 HA 实体。`alarm/suffocation` 注册为 `binary_sensor`，并配置 `device_class: problem`，以便触发 HA 警报自动化。

> **HA 2026.x 实施注意事项**：
> - MQTT broker 连接不再走 YAML（`broker`/`port`/`username` 等已移除），必须通过 HA UI 的 config entry 配置（`scripts/init_ha_mqtt.sh` 可半自动注入）。
> - discovery payload 的 `value_template` 须用 `value_json.value` 解析 JSON payload，不能用裸 `value`（后者匹配整个消息字符串，对 JSON 永远失败 → 实体显示 unknown）。
> - discovery 的 `name` 字段决定 entity_id 的 slug；中文 name 会被 slugify 成拼音导致 automations/dashboard 引用失效，故 name 用英文。
> - 心跳/状态消息须 `retain=True`，否则 HA 重启后状态丢失显示 disconnected。

---

## 4. 端到端延迟预算与 SLA

### 4.1 端到端报警延迟预算（V2 防窒息，最关键场景）

| 环节 | 预算 | 说明 |
|---|---|---|
| 摄像头编码 + 网络 | 200 ms | LAN RTSP |
| 解码 + 推理（iGPU） | 150 ms | 单帧 YOLOv8n INT8 on iGPU |
| 周期推理间隔 | ≤ 3000 ms | **关键参数**：每 3s 强制一次推理，与 Motion 无关 |
| 状态持续判定（10s FSM） | 10000 ms | 见 §6.4（可配置，但 <10s 才有抢救意义） |
| MQTT 传输 + HA 自动化 | 300 ms | LAN |
| 报警通道 T1/T2 触发 | 500 ms | 推送 + 蜂鸣器 |
| **总计（事件发生 → 报警响起）** | **≤ 14.5 s** | 含 10s 确认窗口 |

> ⚠️ 若需更快，可把 `持续判定` 降至 5s，但会显著提高误报率。须在评测后定（§10.1）。

### 4.2 SLA 矩阵

| 指标 | MVP 目标 | 测量方法 |
|---|---|---|
| 手机预览延迟（LAN WebRTC） | < 500 ms | go2rtc 统计 + 人工秒表对拍 |
| 单路视频 CPU 占用（开录像） | < 15% | `docker stats` 稳态 5 分钟均值 |
| 单路视频 CPU 占用（仅预览） | < 8% | 同上 |
| 哭声检测漏报率 | < 10% | 评测集（§10.1），目标高召回 |
| 哭声检测误报率 | < 5 次/小时（静音环境） | 同上 |
| 心跳→看门狗触发 | 失联 60s 内告警 | 主动 kill 服务测试 |
| 单服务可用性 | > 99.5%/月 | docker 自动重启 + uptime 统计 |

> v1.0 中「CPU < 5%」被修订为「< 15%」：Frigate 即使全硬解，色彩转换/Motion/录像封装仍有开销，5% 不现实。见 §14.2。

---

## 5. 详细功能与算法设计

### 5.1 视频流处理（Frigate NVR）

**职责边界（v1.1 修订）**：Frigate 仅负责拉流、硬解码、Motion 检测（ROI）、录像、go2rtc 低延迟预览。**不**负责防窒息推理。

#### 5.1.1 硬件解码（Intel QuickSync Video，经 VAAPI）

> 术语修正：Intel 核显的媒体引擎是 **QuickSync Video (QSV)**，经 **VAAPI** 暴露。**不是 VPU**（VPU 在 Intel 语境指 Movidius 等独立视觉单元，会误导硬件选型）。见 §14.4。

- Docker Compose 必须挂载 `/dev/dri`，并确保容器内用户对 `renderD128` 有读写权限：
  ```yaml
  devices:
    - /dev/dri:/dev/dri
  group_add:
    - "${RENDER_GID:-104}"   # 宿主机 video/render 组 GID，见 .env
  ```
- 运行时检测渲染节点：`scripts/healthcheck.sh` 校验 `/dev/dri/renderD128` 存在且可写；缺失则降级为软解并发出 `watchdog` 告警（**fail-loud**）。
- Frigate `config.yml` 中 `ffmpeg.hwaccel_args` 使用 `preset-intel-qsv-h264` / `preset-intel-qsv-h265`。

#### 5.1.2 Motion 检测与 ROI（MVP 动态算法）

- 开启基于像素级的 Motion Detection（Frigate `motion`）。
- 在配置中框选**婴儿床区域 ROI**（`zones` + `motion.mask`），非 ROI 扰动直接过滤。
- **明确边界**：Motion 门控**仅用于省电类动态事件**（宝宝在床/翻身记录）。**Motion 门控绝不用于防窒息检测**——理由见 §14.1（最危险的俯卧/口鼻遮挡状态动作最小，Motion 永不触发）。

#### 5.1.3 go2rtc 低延迟预览

- Frigate 内置 go2rtc，RTSP 在局域网内转 WebRTC，供 HA Companion App 实时预览。
- 延迟目标 < 500ms（**前提：局域网直连，无 NAT/中转**）。若经 HA WebRTC 中转或跨网段，须重新评估。
- HA 通过 `WebRTC Camera` 集成接入。

#### 5.1.4 Frigate 配置骨架（`config/frigate/config.yml`）

```yaml
mqtt:
  host: mosquitto
  user: ${FRIGATE_MQTT_USER}
  password: ${FRIGATE_MQTT_PASS}

detectors: {}            # MVP 不启用 AI detector；V2 防窒息走独立微服务
hwaccel: intel-qsv       # 见 docs：preset 选择

cameras:
  nursery_cam_01:
    ffmpeg:
      inputs:
        - path: ${CAM01_RTSP_URL}
          input_args: preset-rtsp-generic
          roles: [detect, record]
      hwaccel_args: preset-intel-qsv-h264
      output_args:
        record: preset-record-generic-audio-copy
    motion:
      mask:
        - 0,0,1920,0,1920,200,0,200        # 屏蔽天花板
      # 婴儿床 ROI 通过 zones 定义
    zones:
      crib:
        coordinates: 500,300,1400,300,1400,800,500,800
    record:
      enabled: true
      retain:
        days: 2                            # 见 §7 磁盘规划
      events:
        retain:
          default: 3
    go2rtc:
      streams:
        nursery_cam_01: ${CAM01_RTSP_URL}
```

### 5.2 音频处理与哭声检测微服务（MVP 核心）

#### 5.2.1 数据流

```
RTSP 音频流 ──FFmpeg 持久拉流──► PCM (16kHz/mono/S16LE) ──► 分帧(0.96s) ──► YAMNet/ONNX ──► 滑动窗口平滑 ──► MQTT
```

#### 5.2.2 FFmpeg 音频拉流（`audio_source.py`）

- 使用 `ffmpeg` 子进程建立与摄像头音频 RTSP 流的**持久连接**，输出 PCM：
  ```
  ffmpeg -rtsp_transport tcp -i {RTSP_AUDIO_URL} \
         -vn -ac 1 -ar 16000 -f s16le -
  ```
- **前置假设**：须先验证目标摄像头音频流格式（G.711/AAC）与时戳稳定性。廉价摄像头常不规范支持 RTSP 音频。
- **自动重连**：子进程崩溃或 EOF 时，按指数退避重连（初始 1s，上限 30s），并通过 `health` topic 上报 `degraded` 状态；连续失败超阈值（如 5 分钟内拉不起流）触发 `watchdog` 告警。

#### 5.2.3 YAMNet 推理（`yamnet_inference.py`）

> 运行时统一：v1.0 的「TFLite/ONNX」二选一含糊不清。v1.1 统一用 **ONNX Runtime + OpenVINO EP**，与 V2 视频侧运行时一致，减少依赖。见 §14.5。
> **v1.2 修订**：进一步抽象为**可切换后端**（`src/backends/`）——`config.model.backend` 选 `openvino`（原生 OpenVINO，与 V2 完全统一运行时）或 `onnxruntime`（EP 列表）。两者都能直接读 ONNX，无需转换。`yamnet_inference.py` 不再直接 import 推理库，改委托 backend，业务逻辑（标签解析、PCM 归一化、置信度聚合）与后端解耦。
>
> **环境结论（WSL2 + Intel Iris 核显）**：实测宿主机与容器内 OpenVINO `available_devices=['CPU','GPU']`——iGPU **可用**（经 OpenCL/Level Zero 走 `/dev/dxg`，`device: GPU` 直接生效）。容器内 GPU 直通须：挂 `/dev/dxg` + `/usr/lib/wsl`、镜像用 ubuntu base 装 Intel graphics repo 的 NEO 运行时、设 `LD_LIBRARY_PATH=/usr/lib/wsl/lib`（见 §9 部署注、Dockerfile）。`device: GPU` 不可用时仍自动回退 CPU，无副作用。

- 模型：预训练 YAMNet（Qualcomm AI Lab 发布的 ONNX 版，`huggingface.co/qualcomm/YamNet`；输入是 log-mel 频谱而非原始波形）。
- **输入约束（实现关键，最容易踩坑）**：
  - 采样率 **16 kHz**，单声道；
  - 每个推理片段 **0.98 秒**（Qualcomm `app.py` 的 `CHUNK_LENGTH=0.98`，产生 96 帧 mel）；
  - 默认每 **0.48 秒** 滑动一帧（50% overlap）。
- **mel 预处理（`mel_frontend.py`，v1.3 校准）**：PCM → log-mel 频谱 `(1,1,96,64)`，严格对齐 Qualcomm 官方预处理（`torch_audioset.WaveformToInput`，遵循 Google VGGish 流程），等价 `Spectrogram(n_fft=512, power=1, center=True) + MelScale(htk)`。三大易错点：
  - **FFT 补零到 512**（窗长 400，但 FFT 长度 512）——朴素实现直接用 400 会频率分辨率不足；
  - **幅度谱 `|X|`（power=1）**——不是功率谱 `|X|²`；
  - **center padding + HTK mel**（`2595·log10(1+f/700)`）——前后 reflect-pad `fft//2`，窗中心对齐帧起点；三角滤波器不做面积归一化。
  - 校准前（朴素 STFT）真实哭声峰值置信度仅 **0.21**（阈值 0.80，检测失败）；校准后峰值 **0.88**（`41169.wav`，e2e 测试 `test_cry_is_detected` 锁定）。校准回归由 `tests/test_mel_frontend.py::TestCalibration` 守护。
- 输出：521 类，重点提取 `Crying, sobbing`、`Screaming`、`Wail, moan` 等类别置信度，做归并与最大值聚合。
- 后端选择（`config.model.backend`）：
  - `openvino`（默认）：原生 OpenVINO，`device` 不可用时回退 CPU（与 V2 `openvino_inference.py` 一致）；
  - `onnxruntime`：EP 优先级 `OpenVINOExecutionProvider` → `CPUExecutionProvider`（过滤不支持的 EP）。
- 环境验证：`python scripts/verify_inference.py`（用 dummy ONNX 验证两个后端能否加载/推理，打印设备列表与延迟）。

#### 5.2.4 滑动窗口平滑（`smoothing.py`）

- 算法：**3 秒滑动窗口**，窗口内每 0.48s 一帧 ≈ 6 帧。
- 判定：仅当窗口内**连续**帧的哭声置信度 > 0.80 时，判定为「有效啼哭」。
- 退出：连续 5s（≈10 帧）低于 0.5 时清除 crying 状态（防抖，避免状态抖动刷屏）。
- 所有阈值写入 `config.example.yaml`，**禁止硬编码**，便于评测调参。

#### 5.2.5 健康与容灾（`health.py`）

- 每 15s 发布心跳到 `health/audio-cry-detect`，含 `state`（healthy/degraded）、`last_inference_ts`。
- 注册 LWT：连接异常断开时 broker 自动发布 `offline`。
- 若 `last_inference_ts` 超过 10s 未更新（流断了但进程还在），状态降级为 `degraded`。

### 5.3 状态联动与前端展示（Home Assistant）

#### 5.3.1 设备接入（MQTT Discovery + Frigate 集成）

HA 接入分两条路径：

1. **音频/防窒息微服务** → MQTT Discovery：微服务在 `_on_connect` 时发布 discovery payload 到 `homeassistant/binary_sensor/{node}/{entity}/config`，HA 自动注册为实体（crying、health 等）。
2. **Frigate 摄像头** → Frigate HA 集成（第三方 custom_component）：camera 实体及检测/运动传感器由 Frigate 集成（非 MQTT discovery）注册。Frigate 集成不在 HA 核心，须用 `scripts/install_ha_frigate_integration.sh` 安装到 `/config/custom_components/frigate/`，再建 config entry（`scripts/init_ha_frigate.sh`）。

注册的实体：
- `binary_sensor.{cam}_crying`（音频微服务 discovery）
- `binary_sensor.bm_{service}_health`（音频微服务 discovery，看门狗用）
- `camera.{cam}`（Frigate 集成）
- `binary_sensor.{cam}_suffocation_alarm`（V2，防窒息微服务 discovery）
- `sensor.{cam}_pose`（V2）

#### 5.3.2 自动化引擎（`automations.yaml`）

实现的关键自动化：
1. **啼哭提醒**：`crying` ON → HA 推送（T1）。
2. **防窒息报警**（V2）：`suffocation_alarm` ON → T1 推送 + T2 蜂鸣器（见 §5.4）。
3. **看门狗告警**：任一服务心跳 60s 超时 → 推送「系统异常，请人工巡查」（**fail-loud**，宁可吵醒）。

#### 5.3.3 看板（`dashboards/`）

含：实时 WebRTC 预览、各状态实体卡片、安全免责声明卡片（常驻顶部）。

### 5.4 报警与容灾路径（v1.1 新增，最关键章节）

> v1.0 完全缺失「检测到危险后如何叫醒家长」。对一个监护系统，**检测到却叫不醒 = 没检测**。本节是补强核心。

#### 5.4.1 报警通道分层（至少两级，物理独立）

> **实施状态（2026-07）**：T1 手机推送 + T3 看门狗已接入并验证。T2 蜂鸣器设计预留但当前未接入物理硬件——相关 `input_boolean`/automations 已从配置移除，待采购智能插座 + 蜂鸣器后按本节设计补回。报警当前实际走 T1 + T3 两通道。

| 通道 | 实现 | 依赖 | 失效时降级 |
|---|---|---|---|
| **T1 推送** | HA Companion App 高优先级通知（critical 通道，绕过勿扰） | 手机在线 + 推送服务 | 失败计数，触发 T2/T3 |
| **T2 本地蜂鸣器** | 智能插座（Wi-Fi/Zigbee）+ 物理蜂鸣器，由 HA 直接 on；**不依赖云端** | 局域网 + HA + 蜂鸣器供电 | HA 宕机时由宿主机看门狗直连触发 |
| **T3 宿主机看门狗** | 独立 shell 脚本 + cron，监听 broker 心跳，超时即 `paplay` 警报音 / 闪烁 USB 灯 | 宿主机 + 电源 | 最后防线 |

> 设计原则：T1/T2 物理链路独立（推送走互联网，蜂鸣器走局域网 + 本地电源），任一断网/断服仍能响。

#### 5.4.2 容灾矩阵

| 故障 | T1 | T2 | T3 | 结果 |
|---|---|---|---|---|
| 手机断网/关机 | ✗ | ✓ | ✓ | 蜂鸣器响 |
| 局域网断 | ✗ | ✗ | ✓（若宿主机在线） | 宿主机本地警报 |
| HA 宕机 | ✗ | ✗（HA 触发失效） | ✓（看门狗直连） | 宿主机看门狗兜底 |
| Mosquitto 宕机 | 部分 | ✗ | ✓（看门狗探测 broker 端口） | 看门狗告警 |
| 宿主机宕机 | ✗ | ✗ | ✗ | **全系统静默** —— 仅靠外部冗余（如另一台设备跑简化看门狗）兜底；文档须明示此残余风险 |
| 摄像头断电/断网 | ✗（检测侧） | — | — | 看门狗探测不到流 → fail-loud 告警 |

#### 5.4.3 心跳与看门狗实现

- 所有微服务发布心跳（§3.1）。HA 自动化监听：60s 无心跳 → 告警。
- 看门狗脚本 `scripts/healthcheck.sh`（独立于 HA，cron 每 1 分钟）：
  - 检查 Mosquitto 端口 1883 是否可达；
  - 检查 Frigate / 音频微服务容器是否 `running`；
  - 任一异常 → 本地 `paplay` 警报音 + 写入 `system/alarm/watchdog`。

### 5.5 安全加固（v1.1 新增）

> 婴儿房音视频是极高敏感数据，婴儿摄像头被黑事件历史极多。本节不可省略。

- **网络隔离**：摄像头置于独立 VLAN/iot 子网，禁止其主动外联；宿主机仅内网可达。
- **禁止公网**：HA / MQTT / RTSP 一律不暴露公网；远程访问走 VPN（WireGuard/Tailscale）。
- **摄像头强密码**：默认凭据必改；关闭摄像头厂商云（P2P/云端）功能。
- **MQTT 鉴权**：Mosquitto 强制用户名/密码（`allow_anonymous false`），凭据存 `.env`（不入库）；可选启用 TLS（§6.2）。
- **RTSP 鉴权**：使用带凭据的 RTSP URL；URL 仅存于宿主机 `.env`。
- **凭据管理**：所有 secret 走 `.env`（`.gitignore`），`config.example.*` 仅占位。
- **固件**：宿主机与摄像头定期更新；启用 unattended-upgrades（安全补丁）。

---

## 6. V2 防窒息推理微服务设计

> 本节为 V2，MVP 可先跳过。但实施 Agent 须按此架构预留接口（独立微服务、独立 topic）。

### 6.1 职责与数据流

独立 Python 微服务，**独立**从 RTSP 拉流（不复用 Frigate 内部缓存以保证可控帧率与时序），周期性推理，发布睡姿状态与 CRITICAL 报警。

### 6.2 OpenVINO 推理（`openvino_inference.py`）

- 设备：优先 `GPU`（iGPU 经 Intel GPU OpenVINO plugin），无 iGPU 回退 `CPU`。
- 模型：自训 YOLOv8n/v10n，3 类（`face_up`/`face_down`/`covered`），导出 OpenVINO IR（`.xml`+`.bin`），INT8 量化。
- **强制周期推理**：每 3 秒至少一帧，**不**依赖 Motion。这是对 v1.0 缺陷的关键修正（§14.1）。

### 6.3 睡姿分类与召回优先（`pose_classifier.py`）

- 输出 `face_up`/`face_down`/`covered`/`unknown`（`unknown` = 婴儿不在床/检测失败）。
- **召回优先**：对 `face_down`/`covered`，宁可误报不可漏报。阈值取舍以评测集召回率 ≥ 95% 为约束。

### 6.4 10 秒持续状态机（`alarm_fsm.py`）

- 状态机：`CLEAR → (face_down|covered 检测到) → PENDING → (持续 10s) → ALARM`；中途出现 `face_up` 或连续 3 帧 `unknown` 则复位。
- ALARM 发布到 `alarm/suffocation`，RETAIN；恢复时发布 CLEAR。
- **漏报兜底**：若 3 秒内连续多帧 `unknown`（模型看不清），不应默认安全，应降级为「需人工确认」并提示看护。

### 6.5 关于自训模型的诚实评估（重要）

`covered`（口鼻被遮挡）标签从顶视 1080p 摄像头**极难区分**（盖到胸口 vs 盖到口鼻像素差异微小，毯子纹理一致）。预期该类召回率有限。落地策略：

1. **优先验证 `face_down`**（俯卧）单标签可达性，作为 V2 第一交付物。
2. `covered` 作为增强项，标注数据扩充后再迭代；若评测召回不足，**降级为「毯子上沿超过面部线」的几何启发式**（基于人脸关键点/检测框与毯子区域的相对位置）。
3. 全程不得对外宣称 `covered` 检测可靠。

### 6.6 模型训练与数据（前置工作）

> 自训模型不是「配置项」，是科研项目。须单独立项：

- 数据：自建带标注数据集（俯卧/遮挡婴儿图像）；公开数据集几乎不存在，需合规采集或合成增强。
- 流程：YOLO 训练 → 导出 ONNX → OpenVINO MO → POT INT8 量化。
- 评测：见 §10.1，**召回率是硬指标**。
- 交付物：训练脚本 + 数据集说明 + 评测报告（precision/recall/F1）+ 转换脚本。

---

## 7. 数据留存与磁盘规划（v1.1 新增）

- **录像**：Frigate `record` 保留 2 天连续 + 3 天事件；按宿主机磁盘动态调整（`scripts/healthcheck.sh` 监控剩余空间 < 10% 时告警）。
- **音频落盘**：MVP **默认不落盘**原始音频（隐私优先）；仅「啼哭事件片段」可选落盘，保留 24h。`config.example.yaml` 显式开关。
- **磁盘参考**：单路 1080p H.264 连续录像 ≈ 1–2 GB/天；建议 ≥ 64 GB SSD。NVMe 优先（频繁小文件写）。
- **备份**：`scripts/backup.sh` 备份 HA/Frigate/MQTT 配置（不含录像）到外部目录；录像不备份。

---

## 8. 硬件选型参考（BOM）

| 组件 | 参考型号 | 说明 |
|---|---|---|
| 宿主机 | Intel N100/N305 小主机（如 Beelink EQ12/S12 Pro，16GB RAM，500GB NVMe） | 低功耗甜点；N100 跑 MVP 余裕，V2 iGPU 推理可接受 |
| 摄像头 | 任意支持 RTSP/ONVIF + 音频的家用摄像头 | 须先验证音频流（§5.2.2） |
| 蜂鸣器 | 智能插座（如 Sonoff/Tapo）+ 12V 蜂鸣器，或 Zigbee 蜂鸣器 | T2 报警通道 |
| Zigbee 网关（可选） | Sonoff Zigbee dongle | 若用 Zigbee 设备 |
| UPS（可选） | 小型 USB-C UPS / 带 UPS 的插座 | 抵御短时断电 |

---

## 9. 部署与运维

### 9.1 部署步骤（实施 Agent 据此写 README）

1. 宿主机装 Debian 12 + Docker + Docker Compose。
2. `cp .env.example .env`，填入 RTSP URL、MQTT 凭据、`RENDER_GID`。
3. `bash scripts/gen_mosquitto_passwords.sh` 生成 Mosquitto 密码。
4. `docker compose up -d`。
5. 访问 HA 完成引导，配置 MQTT 集成，确认 Discovery 实体出现。
6. Frigate 中框选 ROI（编辑 `config.yml` 的 `zones.crib`）。
7. 跑 `bash scripts/healthcheck.sh` 全绿即就绪。

### 9.2 .env 模板（`.env.example`）

```env
# 摄像头
CAM01_RTSP_URL=rtsp://user:pass@192.168.1.50:554/stream1
CAM01_AUDIO_RTSP_URL=rtsp://user:pass@192.168.1.50:554/stream1

# MQTT
MQTT_USER=babymonitor
MQTT_PASSWORD=changeme
FRIGATE_MQTT_USER=frigate
FRIGATE_MQTT_PASS=changeme

# 硬件加速
RENDER_GID=104            # 宿主机 getent group render | video

# 时区
TZ=Asia/Shanghai
```

### 9.3 docker-compose.yml 骨架（实施 Agent 完善细节）

```yaml
services:
  mosquitto:
    image: eclipse-mosquitto:2
    volumes:
      - ./config/mosquitto/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro
      - ./config/mosquitto/passwords:/mosquitto/passwords:ro
      - mosquitto_data:/mosquitto/data
    restart: unless-stopped

  frigate:
    image: ghcr.io/blakeblackshear/frigate:stable
    devices: [/dev/dri:/dev/dri]
    group_add: ["${RENDER_GID}"]
    volumes:
      - ./config/frigate/config.yml:/config/config.yml:ro
      - frigate_media:/media/frigate
      - /etc/localtime:/etc/localtime:ro
    env_file: .env
    ports: ["5000:5000", "8554:8554"]   # 8554 go2rtc
    restart: unless-stopped
    depends_on: [mosquitto]

  homeassistant:
    image: ghcr.io/home-assistant/home-assistant:stable
    volumes:
      - ./config/homeassistant:/config
      - /etc/localtime:/etc/localtime:ro
    network_mode: host
    privileged: true     # Supervised 需要；Container 模式可缩减
    env_file: .env
    restart: unless-stopped
    depends_on: [mosquitto]

  audio-cry-detect:
    build: ./services/audio-cry-detect
    env_file: .env
    volumes:
      - ./models/yamnet:/models/yamnet:ro
    restart: unless-stopped
    depends_on: [mosquitto]

  # V2 启用：
  # anti-suffocation:
  #   build: ./services/anti-suffocation
  #   devices: [/dev/dri:/dev/dri]
  #   group_add: ["${RENDER_GID}"]

volumes:
  mosquitto_data:
  frigate_media:
```

---

## 10. 评测方法与验收标准

### 10.1 AI 模型评测（必做，否则参数是拍脑袋）

**哭声检测**：
- 准备评测集：≥30 段含哭声 + ≥30 段干扰（说话/电视/家电/白噪音）音频，每段 10–30s。
- 指标：**漏报率**（哭声段未触发比例，目标 <10%）、**误报率**（静音/干扰段每小时误触发次数，目标 <5 次/h）。
- 调参：80% 阈值、3s 窗口为初始值，评测后定。

**防窒息（V2）**：
- 评测集：俯卧/仰卧/遮挡各 ≥100 帧标注。
- 指标：**召回率（recall）是硬指标**，`face_down` 目标 ≥95%；`covered` 给出实测值并降级（§6.5）。

### 10.2 MVP 验收清单

- [ ] 手机 WebRTC 预览延迟 < 500ms（LAN）
- [ ] 单路 CPU < 15%（开录像）
- [ ] 哭声检测满足 §10.1 指标
- [ ] MQTT Discovery 实体全部注册到 HA
- [ ] 心跳看门狗：kill 服务后 60s 内告警
- [ ] T1 + T2 报警通道可用
- [ ] 安全免责声明展示在 HA 看板与启动日志
- [ ] `.env` 无真实凭据入库；Mosquitto 强制鉴权

### 10.3 V2 验收清单

- [ ] iGPU 硬解生效（CPU 较 MVP 进一步下降）
- [ ] 防窒息微服务每 3s 周期推理，不依赖 Motion
- [ ] 10s 持续 FSM 正确触发/复位
- [ ] `face_down` 召回率 ≥95%（评测集）
- [ ] 端到端报警延迟 ≤ 14.5s（§4.1）
- [ ] 全家智能联动（灯光/推送）演示通过

---

## 11. 项目开发计划

### MVP 里程碑

| 里程碑 | 交付物 |
|---|---|
| M1 基础设施 | docker-compose、Mosquitto（鉴权）、HA、Frigate 配置、`.env` 模板 |
| M2 视频底座 | Frigate 硬解 + ROI + go2rtc，HA 看板与 WebRTC 预览 |
| M3 音频微服务 | FFmpeg 拉流、YAMNet/ONNX、滑动窗口、MQTT 发布、健康心跳 |
| M4 报警容灾 | T1 推送、T2 蜂鸣器、T3 看门狗、心跳监听 |
| M5 评测与验收 | §10.1/§10.2 通过，README 与免责声明就位 |

### V2 里程碑

| 里程碑 | 交付物 |
|---|---|
| V2-1 数据与模型 | 数据集、训练脚本、`face_down` 模型、评测报告 |
| V2-2 推理微服务 | OpenVINO iGPU 推理、周期推理、pose 分类、10s FSM |
| V2-3 联动 | `covered` 迭代/降级、全家自动化、端到端延迟验收 |

---

## 12. 残余风险登记册

| 风险 | 等级 | 缓解 |
|---|---|---|
| 漏报致悲剧 | 🔴 极高 | §0 免责 + 多通道报警 + 召回优先 + 强调不替代医用监护 |
| 宿主机单点宕机 → 全静默 | 🟠 高 | T3 看门狗 + 文档明示残余风险 + 可选 UPS/外部冗余 |
| `covered` 不可检测 | 🟠 高 | §6.5 降级为几何启发式，不宣称可靠 |
| 摄像头音频流不规范 | 🟡 中 | §5.2.2 前置验证 + 自动重连 |
| HA Supervised on Ubuntu 不支持 | 🟡 中 | §5.4.1 明确二选一 |
| 隐私泄露（摄像头被黑） | 🟠 高 | §5.5 安全加固全套 |

---

## 13. 术语表

| 术语 | 含义 |
|---|---|
| QSV | Intel QuickSync Video，核显媒体编解码引擎 |
| VAAPI | Video Acceleration API，Linux 上暴露 QSV 的接口 |
| VPU | Vision Processing Unit（Intel 语境指 Movidius 等，**非**核显） |
| ONNX Runtime EP | Execution Provider，如 OpenVINO EP/CPU EP |
| YAMNet | 音频事件分类模型，521 类 |
| LWT | MQTT Last Will and Testament，连接异常断开时 broker 自动发的消息 |
| Fail-loud | 故障时大声告警，而非静默 |
| ROI | Region of Interest，婴儿床区域 |
| FSM | Finite State Machine |

---

## 14. v1.0 → v1.1 修订记录

依据评审意见逐条修订，便于追溯：

1. **§14.1 — Motion 门控防窒息的逻辑缺陷（🔴 严重）**
   - 问题：v1.0「Motion 触发后才跑 AI」，而最危险的俯卧/口鼻遮挡状态动作最小，Motion 永不触发，导致防窒息永远漏报。
   - 修订：Motion 门控**仅**用于省电类动态事件（§5.1.2）；防窒息走独立周期推理（§6.2 每 3s 强制一帧，与 Motion 解耦）。

2. **§14.2 — CPU 占用 5% 不现实（🟠）**
   - 修订：SLA 改为「开录像 <15%，仅预览 <8%」，并标注测量方法（§4.2）。

3. **§14.3 — Frigate 内嵌防窒息模型不合适（🔴）**
   - 问题：Frigate detector 走固定模型格式与目标检测语义，不适合「睡姿分类」，且把模型塞进 Frigate 违背自定的解耦原则。
   - 修订：Frigate 退回 NVR 本职（§5.1）；防窒息为独立 OpenVINO 微服务（§6）。

4. **§14.4 — 术语错误：QSV ≠ VPU（🟠）**
   - 修订：全文术语统一为 QuickSync Video（VAAPI），移除「VPU」误用（§5.1.1、§13）。

5. **§14.5 — YAMNet 运行时含糊（🟡）**
   - 修订：统一 ONNX Runtime + OpenVINO EP，补齐输入约束（16kHz/0.96s/0.48s 滑帧）（§5.2.3）。

6. **§14.6 — 报警「最后一公里」缺失（🔴，新增章节）**
   - 修订：新增 §5.4 报警与容灾路径（T1/T2/T3 三通道、容灾矩阵、心跳看门狗）。

7. **§14.7 — HA Supervised on Ubuntu 不支持（🟡）**
   - 修订：§2.2/§9.1 明确 Debian 12（Supervised）或 Ubuntu（Container）二选一。

8. **§14.8 — 安全免责缺失（🔴，新增）**
   - 修订：新增 §0 安全免责声明，强制固化到所有用户可见界面。

9. **§14.9 — 安全加固缺失（🟠，新增）**
   - 修订：新增 §5.5 安全加固（网络隔离、禁止公网、MQTT 鉴权、强密码）。

10. **§14.10 — 多项章节缺失（🟡，新增）**
    - 修订：新增 §3 消息契约、§4 延迟/SLA、§7 数据留存、§8 BOM、§9 部署、§10 评测、§11 计划、§12 风险登记、§13 术语。

11. **v1.2 — 推理后端抽象化 + 容器 GPU 打通（🟡）**
    - 背景：实测 WSL2 + Intel Iris 核显 iGPU 经 OpenCL/Level Zero（`/dev/dxg`）**可用**，宿主机与容器内 OpenVINO 均 `['CPU','GPU']`。容器 GPU 三个根因已修：基础镜像须 ubuntu（Debian 无 `intel-opencl-icd`）、用 Intel graphics repo、设 `LD_LIBRARY_PATH=/usr/lib/wsl/lib`（NEO 要 dlopen libdxcore.so）。
    - 修订：音频服务从「直接 import onnxruntime」重构为**可切换后端抽象**（`src/backends/`，§5.2.3）：`openvino`（原生，与 V2 统一运行时）或 `onnxruntime`（EP 列表）。PCM 归一化提取为纯函数。默认 `device: GPU`，不可用时自动回退 CPU。

12. **v1.3 — mel 预处理校准（🔴，检测有效性的关键修复）**
    - 背景：采用的 Qualcomm AI Lab YamNet.onnx 输入是 log-mel 频谱（非波形），早期 `mel_frontend.py` 用朴素 STFT（`n_fft=win=400` + 功率谱 `|X|²` + tf mel 公式），与 Qualcomm 官方预处理（`torch_audioset.WaveformToInput`，遵循 VGGish 流程）不一致，导致真实哭声 `41169.wav` 峰值置信度仅 **0.21**（阈值 0.80，检测失败）。
    - 根因（三大差异）：(1) FFT 须补零到 **512**（窗 400）；(2) 须用**幅度谱** `|X|`（power=1）非功率谱；(3) 须 **center padding**（前后 reflect-pad `fft//2`）+ **HTK** mel 公式（`2595·log10(1+f/700)`，三角滤波器不归一化面积）。按高通官方 `app.py`/`torch_audioset` 源码逐一校准。
    - 修订：重写 `mel_frontend.py` 对齐官方语义，校准后与独立 numpy 金标逐元素吻合（`max|diff|<1e-4`），峰值置信度升至 **0.88**。新增校准回归测试 `tests/test_mel_frontend.py::TestCalibration`，e2e 测试新增 `test_cry_is_detected` 锁定检测有效性（§5.2.3、§10）。

---

*文档结束。实施 Agent：请从 §2.3 项目结构开始创建，按 §11 里程碑顺序交付，全程遵守 §0 与 §5.4/§5.5（报警容灾 / 安全加固）。*
