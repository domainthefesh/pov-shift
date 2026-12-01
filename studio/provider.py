import base64
import importlib.util
import json
import os
import sys
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image
from pydantic import BaseModel, SecretStr, model_validator

from .plans import guide_image


DEFAULT_MODEL = "qwen-image-2.0"
BEIJING_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"


VENDORS = {
    "qwen": {"name": "阿里云百炼", "models": [DEFAULT_MODEL, "qwen-image-2.0-pro"],
             "keys_url": "https://help.aliyun.com/zh/model-studio/get-api-key", "key_label": "百炼 API Key（北京）"},
    "openai": {"name": "OpenAI", "models": ["gpt-image-2"],
               "keys_url": "https://platform.openai.com/api-keys", "key_label": "OpenAI API Key"},
    "gemini": {"name": "Google Gemini", "models": ["gemini-3.1-flash-image", "gemini-3-pro-image"],
               "keys_url": "https://aistudio.google.com/apikey", "key_label": "Gemini API Key"},
}
KEY_ENV = {"qwen": "DASHSCOPE_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


class SessionModel(BaseModel):
    api_key: SecretStr
    vendor: str = "qwen"
    model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def supported_model(self):
        if self.vendor not in VENDORS or self.model not in VENDORS[self.vendor]["models"]:
            raise ValueError("请选择与服务商对应的图像模型。")
        return self

    def worker_env(self):
        return {**os.environ, KEY_ENV[self.vendor]: self.api_key.get_secret_value(),
                "POV_IMAGE_PROVIDER": self.vendor, "POV_IMAGE_MODEL": self.model, "POV_IMAGE_ENDPOINT": BEIJING_ENDPOINT}


def app_root():
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def adapter_path():
    return Path(os.environ.get("POV_STUDIO_ADAPTER", app_root() / "pov_shift_model.py")).absolute()


def model_status(session=None):
    if adapter_path().is_file():
        return "adapter", "团队适配器"
    if session:
        return "session", session.model
    vendor = os.getenv("POV_IMAGE_PROVIDER", "qwen")
    if vendor in VENDORS and os.getenv(KEY_ENV[vendor]):
        return "environment", os.getenv("POV_IMAGE_MODEL") or VENDORS[vendor]["models"][0]
    return None, None


def jpeg_bytes(image):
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
    return stream.getvalue()


def checked_json(response):
    if not response.is_success:
        raise ValueError(f"模型服务返回 HTTP {response.status_code}，请检查密钥、型号权限和可用额度。")
    return response.json()


def qwen_edit(client, images, model, key, prompt):
    content = [{"image": "data:image/jpeg;base64," + base64.b64encode(data).decode()} for data in images]
    content.append({"text": prompt})
    endpoint = os.environ.get("POV_IMAGE_ENDPOINT", BEIJING_ENDPOINT)
    payload = {"model": model, "input": {"messages": [{"role": "user", "content": content}]},
               "parameters": {"n": 1, "watermark": False, "prompt_extend": False}}
    reply = checked_json(client.post(endpoint, json=payload, headers={"Authorization": "Bearer " + key}))
    parts = reply["output"]["choices"][0]["message"]["content"]
    url = next((p["image"] for p in parts if "image" in p), "")
    if not url.startswith("https://"):
        raise ValueError("千问没有返回可下载的结果图。")
    data = client.get(url, follow_redirects=True)
    if not data.is_success:
        raise ValueError(f"结果图下载失败（HTTP {data.status_code}）。")
    return data.content


def openai_edit(client, images, model, key, prompt):
    files = [("image[]", (f"image-{n}.jpg", data, "image/jpeg")) for n, data in enumerate(images, 1)]
    reply = checked_json(client.post("https://api.openai.com/v1/images/edits",
        headers={"Authorization": "Bearer " + key}, files=files,
        data={"model": model, "prompt": prompt, "n": "1"}))
    encoded = next((item["b64_json"] for item in reply.get("data", []) if item.get("b64_json")), None)
    if not encoded:
        raise ValueError("OpenAI 没有返回结果图。")
    return base64.b64decode(encoded, validate=True)


def gemini_edit(client, images, model, key, prompt):
    inputs = [{"type": "image", "mime_type": "image/jpeg", "data": base64.b64encode(data).decode()}
              for data in images]
    inputs.append({"type": "text", "text": prompt})
    reply = checked_json(client.post("https://generativelanguage.googleapis.com/v1beta/interactions",
        headers={"x-goog-api-key": key, "Api-Revision": "2026-05-20"},
        json={"model": model, "input": inputs, "response_format": {"type": "image"}, "store": False}))
    for step in reply.get("steps", []):
        if step.get("type") == "model_output":
            for part in step.get("content", []):
                if part.get("type") == "image" and part.get("data"):
                    return base64.b64decode(part["data"], validate=True)
    raise ValueError("Gemini 没有返回结果图，请检查输入图片或调整指令。")


def cloud_edit(source, guide, prompt):
    vendor = os.getenv("POV_IMAGE_PROVIDER", "qwen")
    model = os.getenv("POV_IMAGE_MODEL") or VENDORS[vendor]["models"][0]
    images = [jpeg_bytes(guide), jpeg_bytes(source)] if guide is not None else [jpeg_bytes(source)]
    editors = {"qwen": qwen_edit, "openai": openai_edit, "gemini": gemini_edit}
    with httpx.Client(timeout=120) as client:
        output = editors[vendor](client, images, model, os.environ[KEY_ENV[vendor]], prompt)
    with Image.open(BytesIO(output)) as result:
        if result.width * result.height > 24_000_000:
            raise ValueError("模型返回图像超过 2400 万像素。")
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
