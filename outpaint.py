"""图像画面扩展（outpainting）：百炼官方 wanx2.1-imageedit 的 expand 功能。

你给一张图，模型保持原画面不变，向左右两侧自然延伸出全新的场景内容——
这正是"两侧新区域是全新东西"的正规做法（比给编辑模型画色块可靠）。

流程：提交任务 -> 轮询任务 -> 下载结果（异步，一般 10~20 秒）。

用法：
    $env:DASHSCOPE_API_KEY = "sk-..."
    python outpaint.py "samples/scenes/你的图.png"
    python outpaint.py 图.png --left-scale 1.8 --right-scale 1.8 --out 输出.png

参数（每个方向的扩展比例，范围 1.0~2.0，默认 1.5）：
    --left-scale / --right-scale / --top-scale / --bottom-scale
依赖：仅标准库 + Pillow。
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/aigc/image2image/image-synthesis"
TASK_URL = "https://dashscope.aliyuncs.com/api/v1/tasks/"
MAX_BYTES = 48 * 1024 * 1024

DEFAULT_PROMPT = (
    "保持原画面内容完全不变，向左右两侧自然延伸场景："
    "延续墙面、地面、物体分布与光照方向，让左右两侧生成与中间场景连贯一致的全新内容。"
)


def api_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY", "")
    if not key:
        raise ValueError("未读取到百炼 API Key：请先设置 $env:DASHSCOPE_API_KEY = \"sk-...\"")
    return key


def data_uri(image: Image.Image) -> str:
    img = image.convert("RGB")
    if max(img.size) > 4096:
        img.thumbnail((4096, 4096))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def request_json(url: str, method: str, payload: dict | None = None,
                 extra_headers: dict | None = None, timeout: int = 60) -> dict:
    headers = {"Authorization": "Bearer " + api_key(),
               "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("响应体异常过大，已中止。")
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise ValueError(f"HTTP {exc.code}：{detail[:300]}") from exc
    except urllib.error.URLError as exc:
        raise ValueError("无法连接模型服务，请检查网络后重试。") from exc


def create_task(uri: str, prompt: str, top: float, bottom: float,
                left: float, right: float) -> str:
    payload = {
        "model": "wanx2.1-imageedit",
        "input": {"function": "expand", "prompt": prompt, "base_image_url": uri},
        "parameters": {"n": 1, "watermark": False,
                       "top_scale": top, "bottom_scale": bottom,
                       "left_scale": left, "right_scale": right},
    }
    data = request_json(ENDPOINT, "POST", payload,
                        extra_headers={"X-DashScope-Async": "enable"})
    output = data.get("output") or {}
    task_id = output.get("task_id")
    if not task_id:
        raise ValueError(f"创建任务失败：{data.get('code','')} {data.get('message','')}")
    return task_id


def poll_result(task_id: str, timeout: int = 240) -> str:
    deadline = time.monotonic() + timeout
    while True:
        data = request_json(TASK_URL + task_id, "GET", timeout=30)
        output = data.get("output") or {}
        status = output.get("task_status", "")
        if status == "SUCCEEDED":
            results = output.get("results") or []
            if results and results[0].get("url"):
                return results[0]["url"]
            raise ValueError("任务成功但没有返回图像链接。")
        if status in ("FAILED", "CANCELED", "UNKNOWN"):
            raise ValueError(f"任务失败（{status}）：{json.dumps(output, ensure_ascii=False)[:300]}")
        if time.monotonic() >= deadline:
            raise ValueError("等待超时，任务可能仍在排队，稍后重试。")
        time.sleep(2)


def download(url: str) -> Image.Image:
    req = urllib.request.Request(url, headers={"User-Agent": "pov-shift/1.0"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        body = resp.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("结果图超过 48 MB，已中止。")
    with Image.open(io.BytesIO(body)) as img:
        return img.convert("RGB").copy()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("--left-scale", type=float, default=1.5)
    ap.add_argument("--right-scale", type=float, default=1.5)
    ap.add_argument("--top-scale", type=float, default=1.0)
    ap.add_argument("--bottom-scale", type=float, default=1.0)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    for name, v in (("left", args.left_scale), ("right", args.right_scale),
                    ("top", args.top_scale), ("bottom", args.bottom_scale)):
        if not 1.0 <= v <= 2.0:
            print(f"--{name}-scale 必须在 1.0~2.0 之间"); return 1

    scene = Path(args.scene)
    if not scene.is_file():
        print(f"找不到 {scene}"); return 1
    out = Path(args.out) if args.out else scene.with_name(f"{scene.stem}-outpaint.png")

    with Image.open(scene) as raw:
        source = raw.convert("RGB").copy()
    print(f"原图 {source.size}，左右各扩展 x{args.left_scale}/x{args.right_scale}")
    print("提交画面扩展任务（wanx2.1-imageedit / expand）…")
    task_id = create_task(data_uri(source), DEFAULT_PROMPT,
                          args.top_scale, args.bottom_scale,
                          args.left_scale, args.right_scale)
    print(f"任务已创建 {task_id}，等待出图…")
    url = poll_result(task_id)
    result = download(url)
    result.save(out)
    print(f"[ok] 已保存 {out}（{result.size}）")
    print("对照原图看：中间是否原样，左右两侧是否长出了连贯的新场景。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
