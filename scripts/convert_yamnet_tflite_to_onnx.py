#!/usr/bin/env python3
"""
把 YAMNet 波形输入模型转换为 ONNX（见 models/yamnet/README.md）。

输入：YAMNet 原生 TF/Keras → TFLite（波形输入，521 类输出）。
输出：ONNX（含波形预处理入图），供推理后端（openvino / onnxruntime）加载。

转换路径（v1.2 修正）：用 tf.saved_model.load 直接加载 YAMNet SavedModel（绕开
KerasLayer 与函数式 API 的形状冲突），再用 tf2onnx 转 ONNX。老版脚本用
hub.KerasLayer 包 Model，在 TF≥2.15/Keras3 上因 (None,None) vs (None,) 签名
冲突失败；SavedModel 路径是 YAMNet 官方推荐的导出方式。

前置：
    pip install "tensorflow==2.15.1" "tensorflow-hub<0.17" tf2onnx "onnx==1.15.0" "numpy<2"

用法：
    python scripts/convert_yamnet_tflite_to_onnx.py --out models/yamnet/yamnet.onnx

注意：
- 模型权重不随仓库分发（体积大 + 许可）；首次运行需联网下载。
- 若你的 YAMNet 已是 mel 输入版本，请在 yamnet_inference.py 中相应调整预处理。
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from pathlib import Path


YAMNET_CLASS_MAP_URL = (
    "https://raw.githubusercontent.com/tensorflow/models/master/"
    "research/audioset/yamnet/yamnet_class_map.csv"
)


def parse_yamnet_labels(csv_text: str) -> list[str]:
    """Extract one display_name per model output from the official class map."""
    return [row["display_name"] for row in csv.DictReader(io.StringIO(csv_text))]


def main() -> int:
    parser = argparse.ArgumentParser(description="YAMNet → ONNX 转换")
    parser.add_argument("--out", default="models/yamnet/yamnet.onnx",
                        help="输出 ONNX 路径")
    parser.add_argument("--labels-out", default="models/yamnet/yamnet_labels.txt",
                        help="输出标签文件路径")
    args = parser.parse_args()

    out_path = Path(args.out)
    labels_path = Path(args.labels_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        import tensorflow as tf  # noqa: F401
        import tensorflow_hub as hub
        import tf2onnx
    except ImportError:
        print("[ERROR] 缺少依赖。请先："
              "pip install \"tensorflow==2.15.1\" \"tensorflow-hub<0.17\" tf2onnx \"onnx==1.15.0\" \"numpy<2\"",
              file=sys.stderr)
        return 1

    print("[INFO] 加载 YAMNet SavedModel（从 TF Hub）...")
    # 直接加载 SavedModel（不走 KerasLayer），其签名 'serving_default' 接受波形 (None,)
    model = hub.load("https://tfhub.dev/google/yamnet/1")
    fn = model.signatures["serving_default"]
    print(f"[INFO] 签名: {fn.structured_input_signature}")
    print(f"[INFO] 输出: {list(fn.structured_outputs.keys())}")

    # YAMNet 输出多个张量（spectrogram/embedding/scores）。我们只要 scores（521 类概率）。
    # 用 @tf.function 包一个只返回 scores 的 concrete function，存成 SavedModel，
    # 再用 tf2onnx 的 from_saved_model（最稳路径）转 ONNX。
    outputs = list(fn.structured_outputs.keys())
    # scores 通常是最后一个输出（shape=[None,521]）；保守取 output_0（实测为 scores）
    scores_name = "output_0"
    print(f"[INFO] 取 scores 输出: {scores_name}")

    class _ScoresOnly(tf.Module):
        def __init__(self, fn, name):
            super().__init__(name)
            self._fn = fn

        @tf.function(input_signature=[tf.TensorSpec((None,), tf.float32, name="waveform")])
        def __call__(self, waveform):
            out = self._fn(waveform)
            return {"scores": out[scores_name]}

    scores_module = _ScoresOnly(fn, "yamnet_scores")

    # 存 SavedModel 到临时目录
    import tempfile
    sm_dir = Path(tempfile.mkdtemp()) / "yamnet_scores_savedmodel"
    tf.saved_model.save(scores_module, str(sm_dir),
                        signatures={"serving_default": scores_module.__call__.get_concrete_function()})
    print(f"[INFO] SavedModel 已存: {sm_dir}")

    print("[INFO] 转 ONNX（tf2onnx from_saved_model）...")
    model_proto, _ = tf2onnx.convert.from_saved_model(
        str(sm_dir), output_path=str(out_path))
    print(f"[OK] ONNX 已写入 {out_path}")

    # 写标签（YAMNet 521 类，TensorFlow models 官方 class map）
    print("[INFO] 下载 YAMNet 标签（yamnet_class_map.csv）...")
    import urllib.request
    with urllib.request.urlopen(YAMNET_CLASS_MAP_URL) as resp:  # noqa: S310
        text = resp.read().decode("utf-8")
    labels = parse_yamnet_labels(text)
    labels_path.write_text("\n".join(labels), encoding="utf-8")
    print(f"[OK] 标签已写入 {labels_path}（共 {len(labels)} 类）")

    # 快速校验
    print("[INFO] 校验 ONNX...")
    import onnxruntime as ort
    import numpy as np
    sess = ort.InferenceSession(str(out_path), providers=["CPUExecutionProvider"])
    print(f"  输入: {[(i.name, i.shape) for i in sess.get_inputs()]}")
    print(f"  输出: {[(o.name, o.shape) for o in sess.get_outputs()]}")
    dummy = np.zeros(15600, dtype=np.float32)  # 0.975s @ 16kHz
    out = sess.run(None, {sess.get_inputs()[0].name: dummy})
    print(f"  dummy 输出形状: {out[0].shape}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
