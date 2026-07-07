#!/usr/bin/env python3
"""
把 YAMNet TFLite 模型转换为 ONNX（见 docs/DESIGN.md §5.2.3、§14.5）。

输入：YAMNet 原生 TF/Keras → TFLite（波形输入，521 类输出）。
输出：ONNX（含波形预处理入图），供 onnxruntime + OpenVINO EP 加载。

由于 TFLite → ONNX 没有官方直转，本脚本采用「Keras → ONNX」路径：
1. 从 TensorFlow Hub 加载 YAMNet Keras 模型（输入波形）；
2. 用 tf2onnx 转为 ONNX，保持波形输入；
3. 校验输入为 (None,) 波形，输出为 (None, 521) 概率。

前置：
    pip install tensorflow tensorflow-hub tf2onnx onnxruntime

用法：
    python scripts/convert_yamnet_tflite_to_onnx.py --out models/yamnet/yamnet.onnx

注意：
- 模型权重不随仓库分发（体积大 + 许可）；首次运行需联网下载。
- 若你的 YAMNet 已是 mel 输入版本，请在 yamnet_inference.py 中相应调整预处理。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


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
              "pip install tensorflow tensorflow-hub tf2onnx onnxruntime", file=sys.stderr)
        return 1

    print("[INFO] 加载 YAMNet Keras 模型（从 TF Hub）...")
    # YAMNet (v1): 输入 0.96s 16kHz 波形 (None,); 输出 (1, 521)
    model = hub.KerasLayer("https://tfhub.dev/google/yamnet/1")

    # 包成 Keras Model 以便 tf2onnx 转换
    import tensorflow as tf
    inputs = tf.keras.Input(shape=(None,), dtype=tf.float32, name="waveform")
    outputs, embeddings = model(inputs)  # YAMNet 返回 (scores, embedding)
    keras_model = tf.keras.Model(inputs, outputs)

    print("[INFO] 转 ONNX...")
    import tf2onnx
    spec = (tf.TensorSpec((None, None), tf.float32, name="waveform"),)
    model_proto, _ = tf2onnx.convert.from_keras(keras_model, input_signature=spec,
                                                output_path=str(out_path))
    print(f"[OK] ONNX 已写入 {out_path}")

    # 写标签（YAMNet 521 类，TF Hub 仓库 yamnet_label_map.csv）
    print("[INFO] 下载 YAMNet 标签（yamnet_label_map.csv）...")
    import urllib.request
    import csv
    import io
    url = "https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_label_map.csv"
    with urllib.request.urlopen(url) as resp:  # noqa: S310 - 官方仓库固定 URL
        text = resp.read().decode("utf-8")
    labels = []
    for row in csv.DictReader(io.StringIO(text)):
        # CSV 列: index,mid,display_name
        labels.append(row["display_name"])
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
