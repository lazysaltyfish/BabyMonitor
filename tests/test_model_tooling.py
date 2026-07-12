import importlib.util
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts/convert_yamnet_tflite_to_onnx.py"


def load_conversion_tool():
    spec = importlib.util.spec_from_file_location("yamnet_conversion_tool", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_conversion_tool_uses_official_yamnet_class_map_and_display_names():
    tool = load_conversion_tool()
    assert tool.YAMNET_CLASS_MAP_URL == (
        "https://raw.githubusercontent.com/tensorflow/models/master/"
        "research/audioset/yamnet/yamnet_class_map.csv"
    )
    csv_text = (
        "index,mid,display_name\n"
        "0,/m/09x0r,Speech\n"
        '1,/m/0ytgt,"Child speech, kid speaking"\n'
    )
    assert tool.parse_yamnet_labels(csv_text) == [
        "Speech",
        "Child speech, kid speaking",
    ]
