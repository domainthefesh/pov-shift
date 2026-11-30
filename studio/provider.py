import base64
import importlib.util
import json
import os
import sys
from io import BytesIO
from pathlib import Path
from typing import Literal

import httpx
from PIL import Image
from pydantic import BaseModel, SecretStr

from .plans import guide_image


DEFAULT_MODEL = "qwen-image-2.0"
BEIJING_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"


class SessionModel(BaseModel):
    api_key: SecretStr
    model: Literal["qwen-image-2.0", "qwen-image-2.0-pro"] = DEFAULT_MODEL

    def worker_env(self):
        return {**os.environ, "DASHSCOPE_API_KEY": self.api_key.get_secret_value(),
                "POV_IMAGE_MODEL": self.model, "POV_IMAGE_ENDPOINT": BEIJING_ENDPOINT}


def app_root():
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def adapter_path():
    return Path(os.environ.get("POV_STUDIO_ADAPTER", app_root() / "pov_shift_model.py")).absolute()


def model_status(session=None):
    if adapter_path().is_file():
        return "adapter", "团队适配器"
    if os.environ.get("DASHSCOPE_API_KEY"):
        return "environment", os.environ.get("POV_IMAGE_MODEL", DEFAULT_MODEL)
    if session:
        return "session", session.model
    return None, None


def image_uri(image):
    # Keep transport compact; preserve the original on local disk.
    prepared = image.copy()
    prepared.thumbnail((1800, 1800))
    background = Image.new("RGB", prepared.size, "white")
    if prepared.mode == "RGBA":
        background.paste(prepared, mask=prepared.getchannel("A"))
    else:
        background.paste(prepared.convert("RGB"))
    stream = BytesIO()
    background.save(stream, "JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode()


def cloud_edit(source, guide, prompt):
    content = ([{"image": image_uri(guide)}] if guide else []) + [
        {"image": image_uri(source)}, {"text": prompt}]
    endpoint = os.environ.get("POV_IMAGE_ENDPOINT", BEIJING_ENDPOINT)
    payload = {"model": os.environ.get("POV_IMAGE_MODEL", DEFAULT_MODEL),
               "input": {"messages": [{"role": "user", "content": content}]},
               "parameters": {"n": 1, "watermark": False, "prompt_extend": False}}
    with httpx.Client(timeout=100) as client:
        response = client.post(endpoint, json=payload, headers={
            "Authorization": "Bearer " + os.environ["DASHSCOPE_API_KEY"]})
        if not response.is_success:
            raise ValueError(f"模型服务返回 HTTP {response.status_code}，请检查额度、型号和服务端配置。")
        parts = response.json()["output"]["choices"][0]["message"]["content"]
        url = next((p["image"] for p in parts if "image" in p), "")
        if not url.startswith("https://"):
            raise ValueError("模型服务没有返回可下载的结果图。")
        data = client.get(url, follow_redirects=True)
        data.raise_for_status()
        with Image.open(BytesIO(data.content)) as result:
            return result.copy()


def worker(directory):
    try:
        args = json.loads((directory / "request.json").read_text(encoding="utf-8"))
        with Image.open(args.pop("source_path")) as img:
            source = img.copy()
        ref_path = args.pop("reference_path")
        args["reference_kind"] = "custom" if ref_path else ("preset" if args["method"] == "guided" else "none")
        if ref_path:
            args["preset"] = None
        guide = None
        if ref_path:
            with Image.open(ref_path) as img:
                guide = img.copy()
        elif args["method"] == "guided":
            guide = guide_image(args["preset"])
        adapter = adapter_path()
        cloud_only = args.pop("cloud_only", False)
        if not cloud_only and adapter.is_file():
            spec = importlib.util.spec_from_file_location("pov_shift_model", adapter)
            module = importlib.util.module_from_spec(spec)
            sys.path.insert(0, str(adapter.parent))
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            if not callable(getattr(module, "render_view", None)):
                raise ValueError("适配器需要实现 render_view(image, instruction, reference)，以接收文字与机位图。")
            output = module.render_view(source, args, guide)
        else:
            output = cloud_edit(source, guide, args["prompt"])
        if not isinstance(output, Image.Image) or output.width * output.height > 24_000_000:
            raise ValueError("模型未返回有效尺寸的 PIL 图像。")
        output.save(directory / "result.png", "PNG")
        return 0
    except Exception as exc:
        (directory / "error.txt").write_text(str(exc)[:800] or type(exc).__name__, encoding="utf-8")
        return 1
