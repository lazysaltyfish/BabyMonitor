"""
防窒息推理微服务主程序（V2 scaffold，见 services/anti-suffocation/README.md）。

⚠️ 当前为脚手架占位。完整实现须在模型训练和独立评测完成后：
  RTSP ──► ROI裁剪 ──► 周期推理(每3s,不依赖Motion) ──► 姿态分类 ──► 10s FSM ──► MQTT

启动后即提示当前状态为占位，不进入实际推理。
"""
from __future__ import annotations

import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("anti-suffocation")


def main() -> int:
    log.warning("========================================")
    log.warning("⚠️  本系统不是医疗器械，不能替代医用监护仪。")
    log.warning("========================================")
    log.error(
        "防窒息微服务为 V2 占位：模型尚未训练完成（见 services/anti-suffocation/README.md）。"
        "完成数据采集与 YOLO 训练、导出 OpenVINO IR 后，"
        "填充 src/{frame_source,openvino_inference,pose_classifier,mqtt_client}.py，"
        "并在 docker-compose.yml 取消 anti-suffocation 服务注释。"
    )
    # FSM 与 config 加载逻辑已就绪可测（alarm_fsm.py 已完整实现）
    from src.alarm_fsm import AlarmFSM, FSMConfig
    fsm = AlarmFSM(FSMConfig(persistence_sec=10.0))
    log.info("AlarmFSM 初始状态：%s（占位，不进入推理主循环）", fsm.status)
    return 0


if __name__ == "__main__":
    sys.exit(main())
