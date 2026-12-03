# POV Shift 视角转换工作台

导入一张图片并选择左右肩机位后，工作台在 CPU 上估算逐像素相对深度，计算新机位的重投影底图。所选图像模型参考底图和原图统一编辑画面。可选千问、万相 2.7、OpenAI 或 Gemini。第一人称和自定义机位通过参考图引导编辑。万相 2.1 提供左右肩蒙版补全。

**预览带肩机位** 会在本机重投影场景和固定观察者，无需配置图像模型。右肩机位的肩部从画面左下入镜，左肩机位从右下入镜。生成成功后可查看几何底图与缺区，也可将该机位的肩部投影叠在成片上并单独下载。

Windows 版可运行 [Start-Studio.cmd](Start-Studio.cmd)。源码启动、模型配置和接口见 [工作台开发与使用](docs/framework.md)。

## A · 越肩视角命令行工具（pov3d.py）

第一人称图 → 越肩视角：几何重投影（越肩机位）+ 大模型补图。

### 一句话用法

```powershell
$env:DASHSCOPE_API_KEY = "sk-..."          # 用 wanx 补图时需要
$env:ARK_API_KEY = "..."                    # 用豆包补图时需要
$env:ARK_IMAGE_MODEL = "doubao-seedream-5-5-261028"   # 豆包模型 ID（按控制台实际为准）

python pov3d.py "图片路径.png" --fill wanx --out 输出.png [参数...]
```

依赖：Python 3.10+、numpy、Pillow。补图引擎二选一：`--fill wanx`（百炼，默认）或 `--fill doubao`（火山方舟 Seedream 5.5，需先开通模型）。

### 球场示例参数

```powershell
python pov3d.py 图.png --fill doubao --out OTS_football.png --x 0.16 --y 0.08 --z -0.55 --yaw 8 --fov 0.75 --depth-strength 1.0 --expand-left 80 --expand-top 60 --expand-bottom 25
```

### 参数表

| 参数 | 默认 | 含义 |
|---|---|---|
| --x | 0.16 | 右移系数（负数=左肩视角） |
| --y | 0.10 | 相机向上移动的相对量 |
| --z | -0.35 | 后退系数（负值=后退，越小退得越远、外扩越强） |
| --yaw | 3.0 | 偏航回正角（度），越肩"转回目标"的关键，3~12 |
| --fov | 0.85 | 焦距系数（越小越广角、透视越夸张） |
| --depth-strength | 0.85 | 近大远小视差强度（0=完全正、1=拉满） |
| --expand-left/right/top/bottom | 0 | 在固定画布内移动投影，单位为像素 |
| --depth | heuristic | heuristic 按画面高度估算相对深度。midas 使用预训练深度模型，需要 torch 与 transformers |
| --fill | wanx | wanx / doubao / opencv / none |
| --strict-fill | 关 | 严格扩图模式（结构草稿+更严提示词，减幻觉） |
| --seed | 无 | 万相补图种子，便于对照 |
| --shoulder-img / --shoulder-size | 无 | 左下方加人物素材体现越肩特色 |

### 原理

1. 启发式近度图（下近上远）→ 针孔模型反投影；
2. 越肩机位：右移 + 抬高 + 后退 + 偏航回正（只平移+偏航，无 roll，画面不倾斜）；
3. 重投影光栅化（近处优先），四周自然露出缺失区域；
4. 大模型补图：wanx 蒙版补洞 或 豆包 Seedream 5.5 指令细化（空洞先填结构草稿再让模型细化）。

### 文件关系

- `pov3d.py` 执行相机重投影、选择补图服务并保存结果
- `outpaint.py` 提供万相异步请求、任务轮询、结果下载与独立扩图工具
- `studio/geometry.py` 将同一投影实现接入网页端左右肩预设
