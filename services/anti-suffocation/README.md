# 防窒息推理微服务（V2，脚手架）

> ⚠️ **本服务为 V2 占位，MVP 不启用。** 防窒息检测**不能替代医用监护仪**（见根目录 README 安全免责）。

## 当前状态

`alarm_fsm.py`（10 秒持续状态机）已完整实现并可单元测试。
其余模块（`frame_source.py` / `openvino_inference.py` / `pose_classifier.py` / `mqtt_client.py` / `health.py`）为占位，等待模型就绪。

## 启用前置（见 `docs/DESIGN.md` §6.6）

防窒息模型**不是配置项，是科研项目**：

1. **数据**：自建带标注数据集（俯卧 `face_down` / 仰卧 `face_up` / 遮挡 `covered`）。公开数据集几乎不存在。
2. **训练**：YOLOv8n / YOLOv10n 微调。
3. **导出**：ONNX → OpenVINO IR（`.xml` + `.bin`），INT8 量化。
4. **评测**：`face_down` 召回率 ≥ 95% 是硬指标（`docs/DESIGN.md` §10.1）。

## `covered` 标签的诚实评估（§6.5）

`covered`（口鼻被遮挡）从顶视 1080p 摄像头**极难区分**（盖到胸口 vs 盖到口鼻像素差异微小）。
落地策略：
- **优先验证 `face_down`**（俯卧）单标签可达性，作为 V2 第一交付物。
- `covered` 作为增强项；若评测召回不足，**降级为几何启发式**（人脸关键点与毯子区域相对位置）。
- **全程不得对外宣称 `covered` 检测可靠。**

## 关键架构约束（§6.2）

- **周期推理，不依赖 Motion 门控**（§14.1 关键修正）：最危险的俯卧状态动作最小，Motion 永不触发。本服务每 3s 强制一帧。
- **召回优先**（§6.3）：宁误报不漏报。
- **10s 持续 FSM**（§6.4）：危险姿态持续 ≥10s 才发 CRITICAL，防抖降误报。

## 启用步骤

```bash
# 1. 训练模型并导出到 models/suffocation_openvino/model.{xml,bin}
# 2. 填充 src/{frame_source,openvino_inference,pose_classifier,mqtt_client,health}.py
# 3. 取消 docker-compose.yml 中 anti-suffocation 服务的注释
# 4. docker compose up -d anti-suffocation
```
