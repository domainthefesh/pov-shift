"""Offline calibration and image reprojection for a manually marked scene."""
import argparse
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps


def intrinsics(focal, size):
    width, height = size
    return np.array([[focal, 0, .5], [0, focal * width / height, .5], [0, 0, 1.]])


def projections(layout, pose):
    """Plane-induced homographies in normalized image coordinates.

    A source ray at p has inverse depth q @ p. All planes share R, t and K.
    The ground meets the stand plane at the annotated far edge of the pitch.
    """
    tx, ty, tz, yaw, pitch, roll, log_focal, log_slope = pose
    cy, cp, cr = np.cos([yaw, pitch, roll])
    sy, sp, sr = np.sin([yaw, pitch, roll])
    rotate_y = [[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]
    rotate_x = [[1, 0, 0], [0, cp, -sp], [0, sp, cp]]
    rotate_z = [[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]]
    camera = intrinsics(np.exp(log_focal), layout["target_size"]) @ rotate_z @ rotate_x @ rotate_y
    source_rays = np.linalg.inv(intrinsics(.85, layout["source_size"]))
    edge_left, edge_right = np.asarray(layout["pitch_edge"]) / layout["source_size"][1]
    slope = np.exp(log_slope)
    planes = {"stands": [0, 0, .045], "subject": [0, 0, 1.],
              "ground": [slope * (edge_left-edge_right), slope, .045-slope*edge_left]}
    return {layer: camera @ (source_rays - np.outer([tx, ty, tz], depth))
            for layer, depth in planes.items()}


def project(matrix, points):
    points = np.atleast_2d(points)
    image = np.column_stack([points, np.ones(len(points))]) @ matrix.T
    if np.any(image[:, 2] <= .03):
        raise ValueError("标记点落在相机后方，请缩小目标机位变化。")
    return image[:, :2] / image[:, 2:]


def measurements(layout, matrices):
    source, target = np.array(layout["source_size"]), np.array(layout["target_size"])
    residuals, report = [], {}
    for item in layout["anchors"]:
        xy = project(matrices[item["layer"]], np.array(item["source"]) / source)[0]
        diff = xy - np.array(item["target"]) / target
        residuals.extend(diff * item.get("weight", 1))
        report[item["name"]] = {"xy_fraction": xy.round(4).tolist()}
    for line in layout["lines"]:
        pts = project(matrices[line["layer"]], np.array(line["source"]) / source) * target
        a, b = np.array(line["target"])
        direction = b - a
        normal = np.array([-direction[1], direction[0]]) / np.linalg.norm(direction)
        residuals.extend((pts-a) @ normal / target[0])
        dx, dy = pts[1] - pts[0]
        report[line["name"]] = {"degrees": round(float(np.degrees(np.arctan2(dy, dx))), 2)}
    return np.array(residuals), report


def calibrate(layout):
    # Mild priors resolve ambiguities between zoom, translation and relative depth.
    start = np.array([.32, 0, 0, .32, 0, 0, np.log(.85), np.log(1.6)])
    prior = np.array([.012, .02, .018, .012, .02, .05, .022, .012])
    lower = np.array([-2., -1., -1., -.95, -.65, -.30, np.log(.40), np.log(.40)])
    upper = np.array([2., 1., .65, .95, .65, .30, np.log(1.9), np.log(4.)])

    def residual(p):
        observed, _ = measurements(layout, projections(layout, p))
        return np.r_[observed, (p-start)*prior]

    pose = start.copy()
    damping = .001
    for _ in range(70):
        errors = residual(pose)
        jacobian = np.column_stack([(residual(pose+step)-errors)/1e-5 for step in np.eye(8)*1e-5])
        delta = np.linalg.solve(jacobian.T @ jacobian + damping*np.eye(8), jacobian.T @ errors)
        proposed = np.clip(pose-delta, lower, upper)
        try:
            improved = np.linalg.norm(residual(proposed)) < np.linalg.norm(errors)
        except ValueError:
            improved = False
        if improved:
            change = np.max(np.abs(proposed-pose))
            pose = proposed
            damping = max(damping * .45, 1e-7)
            if change < 1e-7:
                break
        else:
            damping *= 3
            if damping > 1e6:
                break
    return projections(layout, pose), pose


def render(source, layout, matrices):
    """Inverse-sample each surface, removing the foreground from its old position."""
    w, h = source.size
    sw, sh = layout["source_size"]
    if abs(w/h - sw/sh) > .01:
        raise ValueError("原图宽高比与标注不匹配，请使用对应场景的标注。")
    tw, th = layout["target_size"]
    foreground = Image.new("L", (w,h))
    polygon = [(round(x*w/sw), round(y*h/sh)) for x,y in layout["subject"]]
    ImageDraw.Draw(foreground).polygon(polygon, fill=255)
    near = np.asarray(foreground, dtype=bool)
    left, right = np.asarray(layout["pitch_edge"])*h/sh
    ground = np.arange(h)[:,None] >= np.linspace(left,right,w)
    masks = {"stands": ~ground & ~near, "ground": ground & ~near, "subject": near}
    dest = Image.new("RGBA", (tw,th))
    for name,mask in masks.items():
        rgba = source.convert("RGBA")
        rgba.putalpha(Image.fromarray(mask.astype(np.uint8)*255))
        inverse = np.diag([w,h,1]) @ np.linalg.inv(matrices[name]) @ np.diag([1/tw,1/th,1])
        coeff = (inverse / inverse[2,2]).ravel()[:8]
        layer = rgba.transform(dest.size, Image.Transform.PERSPECTIVE, coeff,
                               resample=Image.Resampling.BILINEAR)
        dest.alpha_composite(layer)
    return dest


def merge_fill(frame, missing, generated):
    """Keep observed pixels unchanged when adding a generated completion."""
    if generated.size != frame.size:
        w, h = generated.size
        if abs((w/h) / (frame.width/frame.height) - 1) > .01:
            raise ValueError("补图画幅发生改变，无法与原投影对齐。")
        generated = generated.resize(frame.size, Image.Resampling.LANCZOS)
    return Image.composite(generated.convert("RGB"), frame.convert("RGB"), missing)


def complete_with_wanx(frame, missing, seed):
    if not os.environ.get("DASHSCOPE_API_KEY"):
        raise ValueError("已保存本地草图。要使用万相补图，请先设置 DASHSCOPE_API_KEY。")
    from pov3d import fill_wanx
    holes = np.asarray(missing) > 0
    base = np.array(frame.convert("RGB"))
    base[holes] = 0
    generated = fill_wanx(base, holes, seed=seed)
    return merge_fill(frame, missing, Image.fromarray(generated))


def main():
    ap = argparse.ArgumentParser(description="按场景标注生成机位草图和待补蒙版。默认完全离线。")
    ap.add_argument("image", type=Path)
    ap.add_argument("--layout", type=Path, default=Path(__file__).with_name("football.json"))
    ap.add_argument("--out", type=Path, required=True, help="输出目录")
    ap.add_argument("--wanx", action="store_true", help="向阿里云万相提交一次可能计费的补图任务")
    ap.add_argument("--seed", type=int, help="万相补图种子，便于复现实验")
    args = ap.parse_args()
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        ap.error("请使用新的或空的输出目录，避免覆盖上一次对照。")
    layout = json.loads(args.layout.read_text(encoding="utf-8"))
    matrices, pose = calibrate(layout)
    with Image.open(args.image) as img:
        frame = render(ImageOps.exif_transpose(img).convert("RGB"), layout, matrices)
    confidence = frame.getchannel("A")
    missing = confidence.point(lambda a: 255 if a < 250 else 0)
    args.out.mkdir(parents=True, exist_ok=True)
    frame.save(args.out / "geometry.png")
    missing.save(args.out / "mask.png")
    _, report = measurements(layout, matrices)
    report["unknown_fraction"] = round(float(np.asarray(missing).mean()/255), 4)
    report["pose"] = pose.tolist()
    (args.out / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if args.wanx:
        result = complete_with_wanx(frame, missing, args.seed)
        result.save(args.out / "result.png")


if __name__ == "__main__":
    main()
