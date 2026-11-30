"""File boundary between the desktop process and the team's model adapter."""

import importlib.util
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageOps


SIDES = {"right": "右肩后方", "left": "左肩后方"}
METHODS = {"direct": "直接提示", "guided": "机位引导"}
TIMEOUT_SECONDS = 120


def app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[1]


def read_image(path):
    with Image.open(path) as raw:
        if raw.format not in {"PNG", "JPEG", "WEBP"}:
            raise ValueError("请选择 PNG、JPEG 或 WebP 图片。")
        return ImageOps.exif_transpose(raw).convert("RGBA" if raw.has_transparency_data else "RGB")


def model_worker(adapter, directory, side, method):
    """Executed in a separate process. The adapter owns provider credentials and calls."""
    try:
        if side not in SIDES or method not in METHODS:
            raise ValueError("未知机位或生成方式。")
        spec = importlib.util.spec_from_file_location("pov_shift_model", adapter)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        sys.path.insert(0, str(adapter.parent))
        spec.loader.exec_module(module)
        if not callable(getattr(module, "convert", None)):
            raise ValueError("模型适配器缺少 convert(image, shoulder, mode) 函数。")
        source = read_image(directory / "input.png")
        result = module.convert(source, side, method)
        if not isinstance(result, Image.Image):
            raise ValueError("模型接口应返回 PIL 图片。")
        result.save(directory / "output.png", format="PNG")
        return 0
    except Exception as error:
        (directory / "error.txt").write_text(str(error) or type(error).__name__, encoding="utf-8")
        return 1


def launch_worker(adapter, directory, side, method):
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command += ["-m", "pov_shift"]
    command += ["--model-worker", str(adapter), str(directory), side, method]
    return subprocess.Popen(command, cwd=app_dir(), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
