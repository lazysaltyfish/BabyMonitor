"""
音频哭声检测微服务主程序（见 docs/DESIGN.md 的「当前音频管道与限制」）。

数据流：
  RTSP ──FFmpeg──► PCM(16k/mono/S16) ──分片0.96s──► YAMNet/ONNX ──► 滑动窗口 ──► MQTT

启动：
  python -m src.main              # 用 /app/config.yaml
  python -m src.main --config x   # 指定配置
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

# 让 services/shared 可被导入
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))

from src.audio_source import AudioSourceConfig, FFmpegAudioSource
from src.config import ExternalSettings, load_config
from src.health import HealthMonitor
from src.mqtt_client import MQTTClient, clear_mqtt_readiness_marker
from src.smoothing import CrySmoothing, SmoothingConfig
from src.yamnet_inference import YAMNetInference
import mqtt_contract as C

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("audio-cry-detect")
HEALTH_THREAD_JOIN_TIMEOUT_SEC = 5.0


def main() -> int:
    clear_mqtt_readiness_marker()
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/app/config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    external = ExternalSettings.from_env()

    # 组件装配
    model = YAMNetInference(
        onnx_path=cfg["model"]["onnx_path"],
        labels_path=cfg["model"]["labels_path"],
        cry_classes=cfg["model"]["cry_classes"],
        backend=cfg["model"].get("backend", "onnxruntime"),
        backend_opts=cfg["model"].get("backend_opts"),
        input_mode=cfg["model"].get("input_mode", "waveform"),
    )
    smoothing = CrySmoothing(SmoothingConfig(
        window_sec=cfg["smoothing"]["window_sec"],
        threshold_on=cfg["smoothing"]["threshold_on"],
        threshold_off=cfg["smoothing"]["threshold_off"],
        min_consecutive_frames=cfg["smoothing"]["min_consecutive_frames"],
        hop_seconds=cfg["audio"]["hop_seconds"],
    ))
    health = HealthMonitor(inference_stale_sec=cfg["health"]["inference_stale_sec"])

    contract = C.MQTTContract(
        topic_prefix=external.mqtt_topic_prefix,
        discovery_prefix=external.mqtt_discovery_prefix,
    )
    mqtt_cli = MQTTClient(
        host=external.mqtt_host,
        port=external.mqtt_port,
        username=external.mqtt_username,
        password=external.mqtt_password,
        camera_id=external.camera_id,
        service=C.SERVICE_AUDIO_CRY,
        contract=contract,
        tls=external.mqtt_tls,
        ca_cert=external.mqtt_ca_cert,
    )
    # 安全免责声明：启动日志强提示（见 docs/DESIGN.md 的「安全免责声明」）
    log.warning("========================================")
    log.warning("⚠️  本系统不是医疗器械，不能替代医用监护仪。")
    log.warning("    存在不可避免的漏报风险。")
    log.warning("========================================")

    # FFmpeg → PCM chunk 回调
    def on_chunk(pcm: bytes) -> None:
        try:
            conf = model.infer_cry_confidence(pcm)
            is_crying, flipped = smoothing.update(conf)
            health.mark_inference(conf)
            if flipped:
                log.info("crying=%s conf=%.3f", is_crying, conf)
                mqtt_cli.publish_crying(is_crying, confidence=conf)
        except Exception:
            log.exception("推理回调异常（单帧，跳过）")

    def on_stream_state(state: str, detail: str | None) -> None:
        log.info("流状态 → %s (%s)", state, detail)
        health.set_stream_state(state, detail)

    acfg = cfg["audio"]
    audio_src = FFmpegAudioSource(
        AudioSourceConfig(
            rtsp_url=external.camera_audio_rtsp_url,
            sample_rate=acfg["sample_rate"],
            channels=acfg["channels"],
            chunk_seconds=acfg["chunk_seconds"],
            extra_input_args=cfg["camera"]["ffmpeg"]["extra_input_args"],
            reconnect_initial_sec=cfg["health"]["reconnect_initial_sec"],
            reconnect_max_sec=cfg["health"]["reconnect_max_sec"],
            watchdog_failures=cfg["health"]["watchdog_failures"],
        ),
        on_chunk=on_chunk,
        on_state=on_stream_state,
    )

    # 健康状态每 15 秒发布
    stop = threading.Event()

    def health_loop() -> None:
        while not stop.wait(15):
            state, detail = health.evaluate()
            latest_confidence = detail.pop("latest_confidence")
            last_inference_at = detail.pop("last_inference_at")
            try:
                mqtt_cli.publish_health(
                    state,
                    latest_confidence=latest_confidence,
                    last_inference_at=last_inference_at,
                    **detail,
                )
            except Exception:
                log.exception("健康状态发布失败")

    def handle_sig(signum, frame):
        log.info("收到信号 %s，退出中...", signum)
        stop.set()
        sys.exit(0)

    health_thread = threading.Thread(target=health_loop, daemon=True)
    health_thread_started = False
    try:
        mqtt_cli.start()
        health_thread.start()
        health_thread_started = True
        signal.signal(signal.SIGINT, handle_sig)
        signal.signal(signal.SIGTERM, handle_sig)

        # 阻塞主线程：SystemExit 可打断 FFmpeg stdout read。
        audio_src.run()
    finally:
        active_exception = sys.exc_info()[0] is not None
        cleanup_failure: BaseException | None = None
        stop.set()
        try:
            if health_thread_started:
                health_thread.join(timeout=HEALTH_THREAD_JOIN_TIMEOUT_SEC)
                if health_thread.is_alive():
                    log.warning("健康状态线程未在关闭期限内退出")
        except BaseException as error:
            cleanup_failure = error
            log.exception("健康状态线程关闭失败")
        try:
            audio_src.stop()
        except BaseException as error:
            if cleanup_failure is None:
                cleanup_failure = error
            log.exception("音频源关闭失败")
        try:
            mqtt_cli.stop()
        except BaseException as error:
            if cleanup_failure is None:
                cleanup_failure = error
            log.exception("MQTT 客户端关闭失败")
        if cleanup_failure is not None and not active_exception:
            raise cleanup_failure
    return 0


if __name__ == "__main__":
    sys.exit(main())
