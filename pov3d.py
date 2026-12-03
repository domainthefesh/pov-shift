"""第一人称图片 -> 第三人称越肩视角（OTS）转换。

处理链路：原图 -> 相对深度估计 -> 3D 反投影 -> 越肩相机重投影
          -> 空洞填充 -> 可选透明人物前景 PNG 合成。

重要说明：
- 这是单张图片的单目重建，深度和被遮挡区域无法完美恢复；建议用 --depth midas。
- 代码不会凭空生成真实人物。若要出现后脑、脖子和肩膀，请提供透明背景 PNG。
- --x / --y / --z 是伪世界坐标中的相机位移，不是像素；先小幅调整。
- --expand-left / --expand-bottom 是画面投影偏移，不会扩大画布尺寸。

依赖：pip install torch transformers opencv-python numpy Pillow
首次运行 MiDaS 模型会自动下载（约 470MB）。
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

OUTPAINT_HERE = Path(__file__).resolve().parent / "outpaint.py"
MAX_BYTES = 48 * 1024 * 1024  # 下载结果图的体积上限


def rasterize(img_rgb: np.ndarray, near: np.ndarray, fx: float, fy: float,
              cx: float, cy: float, right: float, up: float, back: float,
              depth_strength: float = 1.0, expand_left: float = 0.0,
              expand_bottom: float = 0.0, expand_right: float = 0.0,
              expand_top: float = 0.0, yaw_deg: float = 0.0):
    """越肩机位重投影（平移 + 可选偏航回正，输出画布与输入同尺寸）。

    near ∈ [0,1]，1=最近（画面下方）。针孔模型：Z=1/inverse_z，
    相机平移 (right, up, back) 后可选绕竖直轴偏航 yaw（正=朝原目标回正，
    即真越肩镜头"移到肩后 + 转回来盯着目标"的视角）。yaw=0 时与 test2 配方完全一致。

    返回 (out HxWx3, holes HxW bool)。
    """
    H, W = img_rgb.shape[:2]
    u, v = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    n = np.broadcast_to(np.asarray(near, dtype=np.float32), (H, W)).copy()
    n = np.nan_to_num(n, nan=0.5, posinf=1.0, neginf=0.0)
    n = np.clip(n, 0.0, 1.0)
    # depth_strength < 1 会压缩远近差异，降低单目深度误差造成的夸张形变。
    n = 0.625 + float(np.clip(depth_strength, 0.0, 1.5)) * (n - 0.625)
    inv_z = 0.25 + 0.75 * n
    Z = 1.0 / inv_z
    X1 = (u - cx) * Z / fx - right
    Y1 = (v - cy) * Z / fy + up
    Z1 = Z + back
    if yaw_deg:
        t = np.deg2rad(yaw_deg)
        c, s = np.cos(t), np.sin(t)
        Xr = X1 * c + Z1 * s
        Zr = -X1 * s + Z1 * c
    else:
        Xr, Zr = X1, Z1
    u1 = fx * Xr / Zr + cx + expand_left - expand_right  # expand_right：内容左移，右边多露出新区域
    v1 = fy * Y1 / Zr + cy - expand_bottom + expand_top  # expand_top：内容下移，上边多露出新区域
    # 先过滤无效深度，避免极端投影值转换为 int32 时溢出。
    finite = np.isfinite(u1) & np.isfinite(v1) & np.isfinite(Zr)
    valid_z = finite & (Zr > 1e-3) & (Zr < 1e4)
    tx = np.zeros((H, W), dtype=np.int32)
    ty = np.zeros((H, W), dtype=np.int32)
    tx[valid_z] = np.rint(u1[valid_z]).astype(np.int32)
    ty[valid_z] = np.rint(v1[valid_z]).astype(np.int32)
    valid = valid_z & (tx >= 0) & (tx < W - 1) & (ty >= 0) & (ty < H - 1)

    idx = np.flatnonzero(valid)
    order = np.argsort(Zr.ravel()[idx], kind="stable")  # 近 -> 远
    u1i = tx.ravel()[idx][order]
    v1i = ty.ravel()[idx][order]
    dest = v1i * W + u1i
    _, first = np.unique(dest, return_index=True)       # 每个像素只留最近的点
    dest = dest[first]
    src = idx[order][first]

    out = np.zeros((H * W, 3), dtype=np.uint8)
    out[dest] = img_rgb.reshape(-1, 3)[src]
    out = out.reshape(H, W, 3)
    holes = np.ones(H * W, dtype=bool)
    holes[dest] = False
    return out, holes.reshape(H, W)


def heuristic_near(width: int, height: int) -> np.ndarray:
    """Use the top of the frame as far and the bottom as near."""
    rows = np.linspace(0.0, 1.0, height, dtype=np.float32)
    return np.broadcast_to(rows[:, None], (height, width))


def normalize_depth_map(depth: np.ndarray, width: int, height: int) -> np.ndarray:
    """把模型深度图稳健归一化为近度图 [0,1]，降低极端值影响。"""
    d = np.asarray(depth, dtype=np.float32)
    if d.ndim == 3:
        d = d[..., 0]
    if d.shape[:2] != (height, width):
        d_img = Image.fromarray(d)
        d = np.asarray(d_img.resize((width, height), Image.Resampling.BICUBIC),
                       dtype=np.float32)
    d = np.nan_to_num(d, nan=0.0, posinf=0.0, neginf=0.0)
    lo, hi = np.percentile(d, (2.0, 98.0))
    if hi - lo < 1e-6:
        return np.full((height, width), 0.5, dtype=np.float32)
    # DPT/MiDaS 的 pipeline 输出通常是亮度越高越近。
    return np.clip((d - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)


def fill_opencv(out: np.ndarray, holes: np.ndarray) -> np.ndarray:
    import cv2
    mask = (holes * 255).astype(np.uint8)
    return cv2.inpaint(out, mask, 3, cv2.INPAINT_TELEA)


def fill_doubao(out: np.ndarray, holes: np.ndarray) -> np.ndarray:
    """豆包 SeedEdit 3.0 补图（火山方舟官方图像编辑接口 images/generations）。

    把空洞先填成结构草稿，再让 SeedEdit 按指令细化补全。
    依赖：ARK_API_KEY；模型名可用 ARK_IMAGE_MODEL 覆盖（默认 doubao-seededit-3-0-i2i-250628）。
    """
    import base64
    import io
    import json
    import os as _os
    import re
    import urllib.error
    import urllib.request

    key = _os.environ.get("ARK_API_KEY", "")
    if not key:
        raise ValueError("未设置 ARK_API_KEY：火山方舟控制台获取后执行 $env:ARK_API_KEY = \"...\"")
    model = _os.environ.get("ARK_IMAGE_MODEL", "doubao-seededit-3-0-i2i-250628")

    base = Image.fromarray(diffuse_prior(out, holes))
    buf = io.BytesIO()
    base.save(buf, "PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    prompt = (
        "这是同一场景机位移动后的宽幅画面，画面四周的部分区域目前是示意草稿、略显模糊。"
        "请把这些区域细化成清晰自然的场景内容：严格延续已有的线条、墙面与地面的走向、材质和光影，"
        "不要发明原图中不存在的物体、门窗、装饰或图案，不要添加人物，"
        "不要生成任何文字、字母、数字、界面元素或水印。中间清晰区域保持完全不变。"
    )

    payload = {
        "model": model,
        "image": [data_uri],
        "prompt": prompt,
        "response_format": "url",
        "watermark": False,
    }
    endpoint = "https://ark.cn-beijing.volces.com/api/v3/images/generations"
    last_error = None

    for attempt in (1, 2):
        try:
            req = urllib.request.Request(
                endpoint, data=json.dumps(payload).encode("utf-8"), method="POST",
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ValueError(
                f"豆包接口 HTTP {exc.code}：{exc.read().decode('utf-8', 'replace')[:400]}") from exc

        try:
            url = data["data"][0]["url"]
        except (KeyError, IndexError, TypeError):
            if attempt == 1:
                print("[提示] 豆包返回格式异常，重试一次…")
                continue
            raise ValueError("豆包返回无法解析：" +
                             json.dumps(data, ensure_ascii=False)[:400])
        try:
            dl = urllib.request.Request(url, headers={"User-Agent": "pov-shift/1.0"})
            with urllib.request.urlopen(dl, timeout=120) as resp:
                content = resp.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ValueError("豆包结果图超过 48 MB，已中止。")
        except (urllib.error.HTTPError, urllib.error.URLError) as exc:
            last_error = exc
            if attempt == 1:
                print("[提示] 豆包图片下载失败，重试一次…")
                continue
            raise ValueError(f"豆包图片下载失败：{exc}") from exc
        with Image.open(io.BytesIO(content)) as img:
            result = np.asarray(img.convert("RGB").copy())
        # 一下载就先落盘，避免后续保存失败白花钱
        try:
            Path("doubao-result.png").write_bytes(content)
            print("[提示] 豆包原始结果已存 doubao-result.png")
        except OSError:
            pass
        return result
    raise ValueError(f"豆包补图失败：{last_error}")


def fill_wanx(out: np.ndarray, holes: np.ndarray, seed: int | None = None,
              strict_fill: bool = False, *, prompt: str | None = None) -> np.ndarray:
    import base64
    import outpaint
    if strict_fill:
        base = Image.fromarray(diffuse_prior(out, holes))  # 结构草稿做底图，压低幻觉
        default_prompt = (
            "画面是同一场景机位移动后的样子，白色蒙版圈出的区域是缺失部分，"
            "底图中这些区域已用大致颜色做了示意草稿。"
            "请严格依据草稿和周围已有的结构补全：保持草稿的颜色、线条走向、材质与光影不变，"
            "只做清晰化和细微衔接，不要发明原图中不存在的物体、门窗、装饰、图案或阴影，"
            "不要添加人物，不要生成任何文字、字母、数字、界面元素或水印。"
            "非蒙版区域保持完全不变。"
        )
    else:
        base = Image.fromarray(out)  # test2 配方：黑洞底图 + 简洁提示词
        default_prompt = (
            "画面是同一场景机位移动后的样子，黑色区域是缺失的墙面、地面和物体边缘。"
            "请只补全这些缺失区域：延续墙地交界、透视走向和光照方向，让补出的内容与周围自然衔接。"
            "非缺失区域必须保持完全不变，不要重绘、不要添加人物或新物体，"
            "不要生成任何文字、字母、数字、界面元素或水印。"
        )
    mask = Image.fromarray((holes * 255).astype(np.uint8), "L")

    def png_uri(img: Image.Image) -> str:
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    parameters: dict = {"n": 1, "watermark": False}
    if seed is not None:
        parameters["seed"] = seed
    payload = {
        "model": "wanx2.1-imageedit",
        "input": {"function": "description_edit_with_mask",
                  "prompt": prompt if prompt is not None else default_prompt,
                  "base_image_url": outpaint.data_uri(base),
                  "mask_image_url": png_uri(mask)},
        "parameters": parameters,
    }
    task = outpaint.request_json(outpaint.ENDPOINT, "POST", payload,
                                 extra_headers={"X-DashScope-Async": "enable"})
    task_id = (task.get("output") or {}).get("task_id")
    if not task_id:
        raise ValueError(f"创建补洞任务失败：{task.get('code','')} {task.get('message','')}")
    url = outpaint.poll_result(task_id)
    return np.asarray(outpaint.download(url))


def paste_shoulder(base: np.ndarray, img_path: str, size_ratio: float,
                   x_ratio: float = 0.02, y_ratio: float = 1.0) -> np.ndarray:
    """合成透明背景的人物后脑/脖子/肩膀 PNG。

    x_ratio、y_ratio 是锚点在画布中的比例；y_ratio=1 表示贴近底边。
    PNG 必须带 Alpha 透明通道，建议素材本身包含头部、脖子和单侧肩膀。
    """
    with Image.open(img_path) as raw:
        shoulder = raw.convert("RGBA")
    H, W = base.shape[:2]
    target_w = max(1, int(W * size_ratio))
    target_h = max(1, int(target_w * shoulder.height / max(shoulder.width, 1)))
    shoulder = shoulder.resize((target_w, target_h), Image.Resampling.LANCZOS)
    canvas = Image.fromarray(base).convert("RGBA")
    x = int(W * x_ratio)
    y = int(H * y_ratio - target_h)
    # 允许素材稍微超出画布边缘，便于做贴边的越肩构图。
    canvas.alpha_composite(shoulder, (x, y))
    return np.asarray(canvas.convert("RGB"))


def harmonize_fill(warped: np.ndarray, holes: np.ndarray, mixed: np.ndarray,
                   harmony: float = 0.5) -> np.ndarray:
    """让补图区域与原图风格统一（强度可调）：直方图颜色对齐 + 轻锐化 + 匹配噪声。"""
    from PIL import ImageFilter
    m = holes
    out = mixed.astype(np.float32).copy()
    if not m.any():
        return np.clip(out, 0, 255).astype(np.uint8)
    src = warped.reshape(-1, 3).astype(np.float32)
    fill_vals = out[m]

    # 1) 每通道直方图匹配（按 harmony 比例混合）
    q = np.linspace(0, 100, 256)
    for c in range(3):
        src_q = np.percentile(src[:, c], q)
        fill_q = np.percentile(fill_vals[:, c], q)
        if fill_q[-1] - fill_q[0] < 1e-6:
            mapped = float(np.median(src[:, c]))
        else:
            mapped = np.interp(fill_vals[:, c], fill_q, src_q)
        out[m, c] = fill_vals[:, c] * (1.0 - harmony) + mapped * harmony

    # 2) 轻锐化（只在洞区及其边缘生效，强度随 harmony）
    im = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    sharp = np.asarray(im.filter(ImageFilter.UnsharpMask(radius=2, percent=50)),
                       dtype=np.float32)
    m2 = Image.fromarray((m * 255).astype(np.uint8), "L")
    m2 = m2.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(2))
    w_sharp = np.asarray(m2, dtype=np.float32)[..., None] / 255.0 * harmony
    out = out * (1.0 - w_sharp) + sharp * w_sharp

    # 3) 匹配原图的高频噪声水平（强度随 harmony）
    blur = np.asarray(Image.fromarray(warped).filter(ImageFilter.GaussianBlur(3)),
                      dtype=np.float32)
    sigma = float((warped.astype(np.float32) - blur).std())
    if sigma > 0.5:
        rng = np.random.default_rng(0)
        out[m] += rng.normal(0.0, sigma * 0.5 * harmony, out[m].shape)
    return np.clip(out, 0, 255).astype(np.uint8)


def composite_back(warped: np.ndarray, holes: np.ndarray, model_result: np.ndarray,
                   blend_px: int = 8, strict: float = 0.5,
                   harmony: float = 0.5) -> np.ndarray:
    """把模型结果的非空洞区域替换回几何原像素（边缘羽化），保证原样区域像素级不变。

    strict ∈ [0,1]：洞区内模型结果与结构草稿的混合比例。strict 越大，
    补图越贴近“原图直线蔓延”的草稿（更严格、更少发明），越小越灵活。
    """
    from PIL import ImageFilter
    H, W = warped.shape[:2]
    if model_result.shape[:2] != (H, W):
        model_result = np.asarray(
            Image.fromarray(model_result).resize((W, H), Image.LANCZOS))
    prior = diffuse_prior(warped, holes)
    mixed = model_result.astype(np.float32) * (1.0 - strict) \
        + prior.astype(np.float32) * strict
    mixed = harmonize_fill(warped, holes, mixed, harmony=harmony)  # 颜色/锐度/纹理对齐原图
    m = Image.fromarray((holes * 255).astype(np.uint8), "L")
    m = m.filter(ImageFilter.MaxFilter(blend_px * 2 + 1))   # 向外扩几像素
    m = m.filter(ImageFilter.GaussianBlur(blend_px))        # 羽化过渡
    weight = np.asarray(m, dtype=np.float32)[..., None] / 255.0
    final = warped.astype(np.float32) * (1.0 - weight) + mixed * weight
    return np.clip(final, 0, 255).astype(np.uint8)


def nearest_fill_h(base: np.ndarray, holes: np.ndarray) -> np.ndarray:
    """按行：洞内像素取同行最近已知像素的颜色（水平蔓延，延续墙线/地面）。"""
    H, W = base.shape[:2]
    out = base.astype(np.float32).copy()
    idx = np.arange(W)
    for y in range(H):
        rh = holes[y]
        if not rh.any():
            continue
        known = idx[~rh]
        if known.size == 0:
            continue
        pos = np.searchsorted(known, idx)
        left = known[np.clip(pos - 1, 0, known.size - 1)]
        right = known[np.clip(pos, 0, known.size - 1)]
        out[y, rh] = (out[y, left][rh] + out[y, right][rh]) / 2.0
    return out


def nearest_fill_v(base: np.ndarray, holes: np.ndarray) -> np.ndarray:
    """按列：洞内像素取同列最近已知像素的颜色（垂直蔓延）。"""
    return np.swapaxes(
        nearest_fill_h(np.swapaxes(base, 0, 1), np.swapaxes(holes, 0, 1)), 0, 1)


def diffuse_prior(warped: np.ndarray, holes: np.ndarray) -> np.ndarray:
    """结构草稿：水平+垂直蔓延平均，作为补图模型的底图（大幅降低幻觉）。"""
    h = nearest_fill_h(warped, holes)
    v = nearest_fill_v(warped, holes)
    return np.clip((h + v) / 2.0, 0, 255).astype(np.uint8)


def trim_flat_bottom(arr: np.ndarray, tol: float = 6.0, max_rows: int = 40) -> np.ndarray:
    """裁掉底部"颜色近乎均匀"的边条（补图在画面最底边常补出灰带）。"""
    H = arr.shape[0]
    cut = 0
    for i in range(1, max_rows + 1):
        row = arr[H - i].astype(np.float32)
        if float(row.std()) <= tol:
            cut = i
        else:
            break
    return arr[:H - cut] if cut else arr


def save_output(img: Image.Image, out: Path) -> Path:
    """保存结果；多级回退：原路径 -> 当前目录 ASCII 名 -> %TEMP% -> JPEG。"""
    import io
    import tempfile
    if img.mode not in ("RGB", "RGBA", "L"):
        img = img.convert("RGB")
    print(f"[提示] 待保存图像：尺寸 {img.size}，模式 {img.mode}")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    candidates = [out, Path("pov3d-out.png"),
                  Path(tempfile.gettempdir()) / "pov3d-out.png"]
    for cand in candidates:
        try:
            Path(cand).write_bytes(data)
            print(f"[ok] 已保存 {cand}")
            return cand
        except OSError as exc:
            print(f"[提示] 保存到 {cand} 失败（{exc}），换下一个…")
    try:
        buf2 = io.BytesIO()
        img.convert("RGB").save(buf2, format="JPEG", quality=95)
        last = Path(tempfile.gettempdir()) / "pov3d-out.jpg"
        Path(last).write_bytes(buf2.getvalue())
        print(f"[ok] 已保存（JPEG 回退）{last}")
        return last
    except OSError as exc:
        raise OSError(f"所有保存路径都失败，最后错误：{exc}") from exc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("--x", type=float, default=0.16,
                    help="相机水平位移：正数右肩、负数左肩；建议先在 0.12~0.22 间试")
    ap.add_argument("--y", type=float, default=0.10,
                    help="相机高度位移；建议 0.05~0.18，过大容易改变俯仰构图")
    ap.add_argument("--z", type=float, default=-0.35,
                    help="相机后退量（负值=后退）；建议先在 -0.25~-0.50 间试")
    ap.add_argument("--depth-strength", type=float, default=0.85,
                    help="深度视差强度；小于 1 会压缩深度差异，降低形变，建议 0.7~0.95")
    ap.add_argument("--expand-left", type=int, default=0,
                    help="左边多扩多少像素（0=不额外扩；越大左边新区域越多）")
    ap.add_argument("--expand-right", type=int, default=0,
                    help="右边多扩多少像素（0=不额外扩；越大右边新区域越多）")
    ap.add_argument("--expand-bottom", type=int, default=0,
                    help="下边多扩多少像素（0=不额外扩；越大下边新区域越多）")
    ap.add_argument("--expand-top", type=int, default=0,
                    help="上边多扩多少像素（0=不额外扩；越大上边新区域越多）")
    ap.add_argument("--yaw", type=float, default=3.0,
                    help="相机偏航角（度），正值朝原目标回正；建议 2~5，避免大角度")
    ap.add_argument("--fov", type=float, default=0.85,
                    help="焦距系数 fx=fy=fov*图像宽；数值越大视角越窄，透视通常更温和")
    ap.add_argument("--blend", type=int, default=8, help="补图接缝的羽化宽度（像素），接缝明显就调大")
    ap.add_argument("--strict", type=float, default=0.5,
                    help="补图严格度 0~1：越大越贴近原图直线蔓延（少发明），越小越灵活")
    ap.add_argument("--harmony", type=float, default=0.5,
                    help="补区风格对齐强度 0~1：越大越贴近原图颜色/锐度/质感，0=不处理")
    ap.add_argument("--keep-original", action="store_true",
                    help="补图后回填原图像素（严格保真模式）；默认关闭=test2 风格（整图模型渲染）")
    ap.add_argument("--seed", type=int, default=None,
                    help="补图随机种子（固定后结果可复现，试几个挑一个好看的）")
    ap.add_argument("--strict-fill", action="store_true",
                    help="严格扩图：给模型看结构草稿+更严提示词，减少幻觉（默认关闭=test2 配方）")
    ap.add_argument("--trim", type=int, default=0,
                    help="自动裁掉底部均匀灰带，最多裁多少行；0=关闭（默认关闭）")
    ap.add_argument("--crop-bottom", type=int, default=0,
                    help="直接裁掉底部 N 行；0=关闭（默认关闭）")
    ap.add_argument("--depth", choices=["heuristic", "midas"], default="heuristic",
                    help="heuristic=近地远天启发式（免安装，默认）；midas=神经网络深度（需装 torch）")
    ap.add_argument("--depth-model", default="Intel/dpt-hybrid-midas")
    ap.add_argument("--fill", choices=["wanx", "doubao", "opencv", "none"], default="wanx")
    ap.add_argument("--shoulder-img", default="", help="肩膀/后脑勺素材图（PNG 带透明底），留空则不画肩膀")
    ap.add_argument("--shoulder-size", type=float, default=0.34,
                    help="人物透明 PNG 宽度占画布比例，默认 0.34")
    ap.add_argument("--shoulder-x", type=float, default=0.02,
                    help="人物 PNG 左边缘位置，按画布宽度比例，默认 0.02")
    ap.add_argument("--shoulder-y", type=float, default=1.0,
                    help="人物 PNG 底边位置，按画布高度比例，默认 1.0")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    scene = Path(args.scene)
    if not scene.is_file():
        print(f"找不到 {scene}"); return 1
    out = Path(args.out) if args.out else scene.with_name(f"{scene.stem}-pov3d.png")

    with Image.open(scene) as raw:
        img = raw.convert("RGB")
    W, H = img.size
    # wanx 接口要求宽高都在 [512, 4096] 像素内，越界先等比缩放
    if min(W, H) < 512 or max(W, H) > 4096:
        s = 512.0 / min(W, H) if min(W, H) < 512 else 1.0
        s = min(s, 4096.0 / max(W, H))
        W2, H2 = max(1, int(round(W * s))), max(1, int(round(H * s)))
        img = img.resize((W2, H2), Image.LANCZOS)
        print(f"已缩放至 wanx 允许范围：{W}x{H} -> {W2}x{H2}")
        W, H = W2, H2

    if args.depth == "heuristic":
        near = heuristic_near(W, H)
        print("启发式近度图完成（近地远天，免安装）")
    else:
        print("加载深度模型（首次会自动下载，约 470MB，请耐心等待）…")
        try:
            from transformers import pipeline
        except ImportError:
            print("[ERR] 缺少 transformers，请先执行：pip install torch transformers opencv-python")
            return 1
        started = time.monotonic()
        estimator = pipeline("depth-estimation", model=args.depth_model)
        res = estimator(img)
        depth = np.asarray(res["depth"], dtype=np.float32)
        near = normalize_depth_map(depth, W, H)
        print(f"深度完成，耗时 {time.monotonic()-started:.1f}s")

    fx = fy = args.fov * W
    cx, cy = W / 2, H / 2
    print(f"越肩位姿（相对系数）：右移 {args.x} · 抬高 {args.y} · 后退 {-args.z}；"
          f"数值越大越强，先跑默认值看方向对不对")
    warped, holes = rasterize(np.asarray(img), near, fx, fy, cx, cy,
                              right=args.x, up=args.y, back=-args.z,
                              depth_strength=args.depth_strength,
                              expand_left=args.expand_left,
                              expand_bottom=args.expand_bottom,
                              expand_right=args.expand_right,
                              expand_top=args.expand_top,
                              yaw_deg=args.yaw)
    hole_ratio = float(holes.mean())
    print(f"重投影完成，缺失区域占比 {hole_ratio:.1%}")
    if hole_ratio > 0.35:
        print("[警告] 空洞超过 35%，相机位移可能过大；建议减小 |x|、|z|、yaw 或 expand 参数。")
    # 调试用中间产物：补洞前的几何结果 + 蒙版
    Image.fromarray(warped).save(Path("pov3d-base.png"))
    Image.fromarray((holes * 255).astype(np.uint8), "L").save(Path("pov3d-mask.png"))
    print("调试中间图已存：pov3d-base.png（补洞前） / pov3d-mask.png（蒙版）")

    fill = args.fill
    if fill == "wanx" and not os.environ.get("DASHSCOPE_API_KEY"):
        print("[提示] 未设置 DASHSCOPE_API_KEY，自动改用 opencv 补洞。")
        fill = "opencv"
    if fill == "wanx":
        print("提交 wanx 蒙版补洞…")
        try:
            result = fill_wanx(warped, holes, seed=args.seed,
                               strict_fill=args.strict_fill)
        except Exception as exc:
            print(f"[ERR] wanx 补洞失败：{exc}")
            return 1
    elif fill == "doubao":
        if not os.environ.get("ARK_API_KEY"):
            print("[ERR] 未设置 ARK_API_KEY，请先执行 $env:ARK_API_KEY = \"你的火山方舟key\"")
            return 1
        print("提交豆包 SeedEdit 补图…")
        try:
            result = fill_doubao(warped, holes)
        except Exception as exc:
            print(f"[ERR] 豆包补图失败：{exc}")
            return 1
    elif fill == "opencv":
        result = fill_opencv(warped, holes)
    else:
        result = warped
    if fill != "none" and args.keep_original:
        result = composite_back(warped, holes, result,
                                blend_px=args.blend, strict=args.strict,
                                harmony=args.harmony)
    if fill != "none" and args.trim > 0:
        trimmed = trim_flat_bottom(result, max_rows=args.trim)
        if trimmed.shape[0] != result.shape[0]:
            print(f"[提示] 已裁掉底部灰带 {result.shape[0] - trimmed.shape[0]} 行")
            result = trimmed
    if args.crop_bottom > 0:
        result = result[:-args.crop_bottom]
        print(f"[提示] 已按参数裁掉底部 {args.crop_bottom} 行")
    if args.shoulder_img:
        try:
            result = paste_shoulder(result, args.shoulder_img, args.shoulder_size,
                                    args.shoulder_x, args.shoulder_y)
        except Exception as exc:
            print(f"[提示] 肩膀素材处理失败（已跳过）：{exc}")
    saved = save_output(Image.fromarray(result), out)
    print(f"[ok] 已保存 {saved}")
    if fill == "none":
        print("黑色区域是空洞（调试用），加 --fill wanx 或 --fill opencv 补上。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
