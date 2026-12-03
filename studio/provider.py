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

from .plans import PROJECTION_PIPELINES, guide_image


DEFAULT_MODEL = "qwen-image-2.0"
WANX_MODEL = "wanx2.1-imageedit"
WAN_EDIT_MODELS = ["wan2.7-image", "wan2.7-image-pro"]
BEIJING_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"


VENDORS = {
    "qwen": {"name": "阿里云百炼", "models": [DEFAULT_MODEL, "qwen-image-2.0-pro"],
             "keys_url": "https://help.aliyun.com/zh/model-studio/get-api-key", "key_label": "百炼 API Key（北京）"},
    "wanx": {"name": "阿里云百炼（万相）", "models": [*WAN_EDIT_MODELS, WANX_MODEL],
             "keys_url": "https://help.aliyun.com/zh/model-studio/get-api-key", "key_label": "百炼 API Key（北京）"},
    "openai": {"name": "OpenAI", "models": ["gpt-image-2"],
               "keys_url": "https://platform.openai.com/api-keys", "key_label": "OpenAI API Key"},
    "gemini": {"name": "Google Gemini", "models": ["gemini-3.1-flash-image", "gemini-3-pro-image"],
               "keys_url": "https://aistudio.google.com/apikey", "key_label": "Gemini API Key"},
}
KEY_ENV = {"qwen": "DASHSCOPE_API_KEY", "wanx": "DASHSCOPE_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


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


def uses_legacy_mask(vendor, model):
    return vendor == "wanx" and model == WANX_MODEL


def validate_pipeline(vendor, model, pipeline, custom):
    if uses_legacy_mask(vendor, model):
        if pipeline == "whole_frame":
            raise ValueError("万相 2.1 使用蒙版补全。整图编辑可选择万相 2.7、千问、OpenAI 或 Gemini。")
        if pipeline == "guided" or custom:
            raise ValueError("第一人称和自定义机位需要支持多图参考的图像模型。")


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


def dashscope_edit(client, images, model, key, prompt):
    content = [{"image": "data:image/jpeg;base64," + base64.b64encode(data).decode()} for data in images]
    content.append({"text": prompt})
    endpoint = os.environ.get("POV_IMAGE_ENDPOINT", BEIJING_ENDPOINT)
    parameters = {"n": 1, "watermark": False}
    if model not in WAN_EDIT_MODELS:
        parameters["prompt_extend"] = False
    payload = {"model": model, "input": {"messages": [{"role": "user", "content": content}]},
               "parameters": parameters}
    reply = checked_json(client.post(endpoint, json=payload, headers={"Authorization": "Bearer " + key}))
    choices = reply.get("output", {}).get("choices", [])
    parts = choices[0].get("message", {}).get("content", []) if choices else []
    url = next((p["image"] for p in parts if "image" in p), "")
    if not url.startswith("https://"):
        raise ValueError("百炼没有返回可下载的结果图。")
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


def wanx_input_size(image):
    shortest, longest = min(image.size), max(image.size)
    scale = min(max(512 / shortest, min(1, 2048 / longest)), 4096 / longest)
    size = tuple(round(side * scale) for side in image.size)
    if min(size) < 512:
        raise ValueError("图片长宽比超出万相支持范围，请使用长宽比不超过 8:1 的图片。")
    return size


def wanx_plain_edit(source, prompt):
    import outpaint

    image = source.convert("RGB").resize(wanx_input_size(source), Image.Resampling.LANCZOS)
    payload = {
        "model": WANX_MODEL,
        "input": {"function": "description_edit", "prompt": prompt, "base_image_url": outpaint.data_uri(image)},
        "parameters": {"n": 1, "watermark": False},
    }
    reply = outpaint.request_json(outpaint.ENDPOINT, "POST", payload, extra_headers={"X-DashScope-Async": "enable"})
    task = (reply.get("output") or {}).get("task_id")
    if not task:
        raise ValueError("万相未返回任务编号，请检查密钥、权限与可用额度。")
    return outpaint.download(outpaint.poll_result(task))


def wanx_mask_edit(projected, mask, prompt):
    import numpy as np
    from pov3d import fill_wanx

    size = wanx_input_size(projected)
    base = projected.resize(size, Image.Resampling.LANCZOS)
    region = mask.resize(size, Image.Resampling.NEAREST)
    return Image.fromarray(fill_wanx(np.asarray(base), np.asarray(region) > 0, prompt=prompt))


def cloud_edit(source, guide, prompt):
    vendor = os.getenv("POV_IMAGE_PROVIDER", "qwen")
    model = os.getenv("POV_IMAGE_MODEL") or VENDORS[vendor]["models"][0]
    if uses_legacy_mask(vendor, model):
        validate_pipeline(vendor, model, "direct", guide is not None)
        return wanx_plain_edit(source, prompt)
    images = [jpeg_bytes(guide), jpeg_bytes(source)] if guide is not None else [jpeg_bytes(source)]
    editors = {"qwen": dashscope_edit, "wanx": dashscope_edit, "openai": openai_edit, "gemini": gemini_edit}
    with httpx.Client(timeout=120) as client:
        output = editors[vendor](client, images, model, os.environ[KEY_ENV[vendor]], prompt)
    with Image.open(BytesIO(output)) as result:
        if result.width * result.height > 24_000_000:
            raise ValueError("模型返回图像超过 2400 万像素。")
        return result.copy()


def adapter_edit(source, args, reference):
    adapter = adapter_path()
    if not adapter.is_file():
        raise ValueError("未找到本任务选用的团队适配器。")
    spec = importlib.util.spec_from_file_location("pov_shift_model", adapter)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(adapter.parent))
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if not callable(getattr(module, "render_view", None)):
        raise ValueError("适配器需要实现 render_view(image, instruction, reference)。")
    return module.render_view(source, args, reference)


def checked_image(output):
    if not isinstance(output, Image.Image) or output.width * output.height > 24_000_000:
        raise ValueError("模型未返回有效尺寸的 PIL 图像。")
    return output


def edit_from_projection(directory, source, args, use_adapter):
    from .geometry import merge, project_with_details

    projection = project_with_details(source, args["preset"])
    projected, mask = projection.image, projection.mask
    args["projection"] = projection.metadata
    if args["pipeline"] == "whole_frame":
        args["reference_kind"] = "projection"
        output = (adapter_edit(source, args, projected.copy()) if use_adapter
                  else cloud_edit(source, projected, args["prompt"]))
    else:
        args["reference_kind"] = "mask"
        if use_adapter:
            filled = adapter_edit(projected.copy(), args, mask.copy())
        elif uses_legacy_mask(os.getenv("POV_IMAGE_PROVIDER"), os.getenv("POV_IMAGE_MODEL")):
            filled = wanx_mask_edit(projected, mask, args["prompt"])
        else:
            filled = cloud_edit(projected, mask, args["prompt"])
        output = merge(projected, mask, checked_image(filled))
    projected.save(directory / "projected.png", "PNG")
    mask.save(directory / "mask.png", "PNG")
    if projection.observer is not None and projection.observer.getchannel("A").getbbox():
        projection.observer.save(directory / "observer.png", "PNG")
    return output


def worker(directory):
    try:
        args = json.loads((directory / "request.json").read_text(encoding="utf-8"))
        with Image.open(args.pop("source_path")) as img:
            source = img.copy()
        ref_path = args.pop("reference_path")
        use_adapter = args.pop("model_source") == "adapter"
        if args["pipeline"] in PROJECTION_PIPELINES:
            output = edit_from_projection(directory, source, args, use_adapter)
        else:
            args["reference_kind"] = "custom" if ref_path else ("preset" if args["method"] == "guided" else "none")
            guide = None
            if ref_path:
                args["preset"] = None
                with Image.open(ref_path) as img:
                    guide = img.copy()
            elif args["method"] == "guided":
                guide = guide_image(args["preset"])
            output = adapter_edit(source, args, guide) if use_adapter else cloud_edit(source, guide, args["prompt"])
        checked_image(output).save(directory / "result.png", "PNG")
        return 0
    except Exception as exc:
        (directory / "error.txt").write_text(str(exc)[:800] or type(exc).__name__, encoding="utf-8")
        return 1
