from dataclasses import asdict, dataclass
from io import BytesIO
import math

from PIL import Image, ImageDraw


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    description: str
    instruction: str
    position: tuple[int, int]


PRESETS = {
    p.id: p for p in (
        Preset("right", "右肩后方", "向右后方拉开，仍朝向原目标", "把相机移到观察者右肩后方，略微后退，仍朝向原注视目标；呈现近景相对远景向左的视差。", (230, 140)),
        Preset("left", "左肩后方", "向左后方拉开，仍朝向原目标", "把相机移到观察者左肩后方，略微后退，仍朝向原注视目标；呈现近景相对远景向右的视差。", (90, 140)),
        Preset("first", "第一人称", "移至主体眼位，从主体看出去", "将机位移到画面主要人物的眼位，沿人物视线向前看；补全被人物躯干遮挡的场景，保留可见景物关系。", (160, 92)),
    )
}


def catalog():
    return [{k: v for k, v in asdict(p).items() if k in {"id", "name", "description"}}
            for p in PRESETS.values()]


def build_plan(preset, note, custom=False, method="guided"):
    if method == "direct":
        pipeline = "direct"
    elif preset in {"left", "right"} and not custom:
        pipeline = "geometry"
    else:
        pipeline = "guided"
    return {"pipeline": pipeline, "prompt": instruction(preset, note, custom, pipeline)}


def instruction(preset, note, custom=False, method="guided"):
    if method == "direct":
        target = ("按第一张机位参考图改变第二张原图的视角。" if custom
                  else f"把原图改为{PRESETS[preset].name}视角。")
    elif method == "geometry":
        target = (
            "输入包括黑白蒙版和已经完成机位重投影的场景图。"
            "只补全蒙版白色的缺失区域，黑色区域已有像素须保持原样。"
            "延续可见的墙面、地面、透视、材质和光照，保持同一场景。"
            "维持草稿的相机位置、构图和图像比例，输出完整场景图，不绘制蒙版、示意线或文字。"
        )
    else:
        target = ("第一张图是机位参考，第二张图是场景原图。参考图只规定构图及镜头朝向。"
                  if custom else "第一张图是俯视机位示意图，第二张图是场景原图。示意图中 OLD 为原机位、NEW 为目标机位、X 为注视目标。")
        target += ("遵循参考图中的相机位置和朝向。" if custom else PRESETS[preset].instruction)
        target += "保持场景身份、光线和主要物体，补全新机位露出的环境。输出一张自然的场景图，去掉示意线和图示文字。"
    return target + ("\n用户补充：" + note.strip() if note.strip() else "")


def guide_image(key):
    # A top-down camera diagram. This contains no synthesized scene pixels.
    p = PRESETS[key]
    canvas = Image.new("RGB", (640, 352), "#172422")
    d = ImageDraw.Draw(canvas)
    for x in range(0, 640, 32):
        d.line((x, 0, x, 352), fill="#273633")
    for y in range(0, 352, 32):
        d.line((0, y, 640, y), fill="#273633")
    tx, ty = 320, 45
    ox, oy = 320, 235 if key == "first" else 187
    nx, ny = p.position[0]*2, p.position[1]*2
    d.line((ox, oy, tx, ty), fill="#80908c", width=3)
    d.line((ox, oy, nx, ny), fill="#b5bfb8", width=3)
    angle = math.atan2(ty-ny, tx-nx)
    rays = [(nx + 110*math.cos(angle+a), ny + 110*math.sin(angle+a)) for a in (-.32, .32)]
    d.polygon([(nx, ny), *rays], fill="#394d3d", outline="#b5e39b")
    d.line((nx, ny, tx, ty), fill="#c1ed99", width=3)
    for x, y, label, color in [(ox, oy, "OLD", "#d2dcd5"), (nx, ny, "NEW", "#c1ed99")]:
        d.ellipse((x-8, y-8, x+8, y+8), fill=color)
        d.text((x+13, y+4), label, fill=color, font_size=28)
    d.line((tx-8, ty-8, tx+8, ty+8), fill="white", width=3)
    d.line((tx-8, ty+8, tx+8, ty-8), fill="white", width=3)
    return canvas


def guide_png(key):
    buffer = BytesIO()
    guide_image(key).save(buffer, "PNG")
    return buffer.getvalue()
