"""Local CPU inference for Depth Anything V2 Small relative inverse depth."""

from functools import lru_cache
import os
from pathlib import Path
import sys

import numpy as np
from PIL import Image

from pov3d import normalize_depth_map


MODEL_DIRECTORY = Path("models") / "depth-anything-v2-small"
MODEL_FILENAME = "model.onnx"
WEIGHTS_FILENAME = "model_quantized.onnx_data"
SHORT_SIDE = 518
LONG_SIDE_LIMIT = 896
PATCH = 14
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _model_path(data_root: Path | None = None) -> Path:
    explicit = os.getenv("POV_DEPTH_MODEL")
    if explicit:
        return Path(explicit).expanduser().resolve()

    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable).parent if frozen else Path(__file__).resolve().parents[1]
    if root.name == "dist" and (root.parent / "frontend" / "package.json").is_file():
        root = root.parent
    data = data_root or Path(os.getenv("POV_STUDIO_DATA") or root / ".studio-data")
    installed = data / MODEL_DIRECTORY / MODEL_FILENAME
    bundled = Path(getattr(sys, "_MEIPASS", root)) / "studio" / "assets" / MODEL_DIRECTORY.name / MODEL_FILENAME
    return bundled if not _has_weights(installed) and _has_weights(bundled) else installed


def _has_weights(model_path: Path) -> bool:
    return model_path.is_file() and model_path.with_name(WEIGHTS_FILENAME).is_file()


def model_available(data_root: Path | None = None) -> bool:
    """Check the deployment prerequisites without loading weights."""
    from importlib.util import find_spec

    return _has_weights(_model_path(data_root)) and find_spec("onnxruntime") is not None


@lru_cache(maxsize=1)
def _load_model(model_path: Path):
    if not _has_weights(model_path):
        raise ValueError(
            "本地深度模型未安装。请运行深度模型安装脚本，或将 POV_DEPTH_MODEL 指向含配套权重的 model.onnx。"
        )
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError("本地深度运行库未安装。请重新安装 requirements-web.txt 中的依赖。") from exc

    options = ort.SessionOptions()
    options.intra_op_num_threads = min(os.cpu_count() or 1, 4)
    options.inter_op_num_threads = 1
    try:
        return ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"],
        )
    except Exception as exc:
        raise ValueError("本地深度模型无法加载。请确认模型与配套权重完整，或重新安装深度模型。") from exc


def _input_size(size: tuple[int, int], shape: list) -> tuple[int, int]:
    width, height = size
    scale = min(SHORT_SIDE / min(size), LONG_SIDE_LIMIT / max(size))

    def axis_size(length, declared):
        if isinstance(declared, int):
            return declared
        return max(PATCH, round(length * scale / PATCH) * PATCH)

    return axis_size(width, shape[3]), axis_size(height, shape[2])


def estimate_near(image: Image.Image) -> np.ndarray:
    """Map RGB pixels to normalized relative near values, with larger values closer."""
    session = _load_model(_model_path())
    spec = session.get_inputs()[0]
    if len(spec.shape) != 4:
        raise ValueError("深度模型的输入格式不兼容，请重新安装项目使用的模型。")
    small = image.resize(_input_size(image.size, spec.shape), Image.Resampling.BICUBIC)
    rgb = np.asarray(small, dtype=np.float32) / 255.0
    tensor = np.ascontiguousarray(((rgb - MEAN) / STD).transpose(2, 0, 1)[None])
    try:
        depth = np.asarray(session.run(None, {spec.name: tensor})[0]).squeeze()
    except Exception as exc:
        raise ValueError("本地深度估计失败，请检查模型是否完整。") from exc
    if depth.ndim != 2 or not np.isfinite(depth).all():
        raise ValueError("本地模型没有返回有效深度图，请更换原图或重新安装深度模型。")
    return normalize_depth_map(depth, *image.size)
