# POV Shift Studio 开发与使用

## 镜头工作台

导入一张 JPG、PNG 或 WebP 原图，选择机位，添加可选说明。工作台显示机位预览和本次模型指令。点击 **保存镜头方案** 可稍后从镜头记录恢复，点击 **生成新视角** 会提交后台任务。

| 机位 | 执行方式 | 可查看内容 |
| --- | --- | --- |
| 左肩后方、右肩后方 | 程序按预设重投影原图，模型参考投影底图的空间布局与原图外观统一编辑画面 | 原图、左右对比、几何底图、投影缺区和最终成片 |
| 第一人称、自定义机位图 | 模型参考机位图和原图，按指令编辑成片。自定义机位图由用户上传 | 原图、左右对比和最终成片 |

几何引导将左右肩映射为横移、抬升、后退、偏航与焦距。程序根据相对深度重新投影像素，目标像素位置发生重叠时保留近处像素，将没有原始样本的位置标为白色，供检查投影。图像模型参考底图构图和原图外观，统一编辑同一画面。工作台保存整幅返图，支持下载 PNG。

## 如何启动

已有 Windows 构建时，运行仓库根目录的 **Start-Studio.cmd**，或双击 **dist/POV-Shift-Studio.exe**。启动器在本机运行 FastAPI 并打开浏览器。默认监听 127.0.0.1:8095。若默认端口被占用，依次尝试 18095、28095。控制台显示实际地址。再次启动会打开已运行的工作室，控制台按 Ctrl+C 停止服务。

从源码开始时，在仓库根目录执行以下 PowerShell 命令。投影使用 NumPy 和 Pillow，可在 CPU 上运行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-web.txt
cd frontend
npm.cmd ci
npm.cmd run build
cd ..
.\.venv\Scripts\python.exe -m studio --open
```

开发时可单独运行 **npm.cmd run dev**。Vite 将 /api 请求代理到 8095 端口的后端。正式构建由 FastAPI 同源提供前端资源与 API。源码版与仓库 dist 中的便携版使用仓库下的 **.studio-data**。单独复制 EXE 时使用 EXE 旁的 **.studio-data**。**POV_STUDIO_DATA** 可指定可写目录，每个目录同时使用一个服务实例。

## 配置图像模型

在工作台点击 **模型待配置**，选择服务商、图像模型，填写对应的 API Key 并点击 **应用配置**。界面中的 **获取密钥** 随服务商切换。窗口配置只在本次后端服务运行期间生效，刷新网页后仍可使用，更换配置或退出服务后可重新录入。生成任务实际调用云端时使用所选账号的权限和额度。

| 服务入口 | 左右越肩 | 第一人称与自定义 |
| --- | --- | --- |
| 阿里云百炼（万相） | 旧型号兼容蒙版补图。万相接收重投影底图、原生缺区蒙版与补全指令，可另做直接提示对照 | 可先保存镜头方案，生成时切换到其他图像服务 |
| 阿里云百炼（千问）、OpenAI、Google Gemini | 图像编辑接口接收几何底图、原图与编辑指令，由模型统一编辑整张画面 | 模型接收机位参考图、原图与编辑指令 |

阿里云百炼使用华北 2（北京）地域的密钥。万相使用 **wanx2.1-imageedit**。 [万相图像编辑](https://help.aliyun.com/zh/model-studio/wanx-image-edit-api-reference) · [千问图像编辑](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api) · [OpenAI 图像编辑](https://developers.openai.com/api/docs/guides/image-generation) · [Gemini 图像编辑](https://ai.google.dev/gemini-api/docs/image-generation)

**通过环境变量配置。** 将 **POV_IMAGE_PROVIDER** 设为 **qwen**、**wanx**、**openai** 或 **gemini**。千问与万相共用 **DASHSCOPE_API_KEY**，另外两家使用 **OPENAI_API_KEY**、**GEMINI_API_KEY**。**POV_IMAGE_MODEL** 可指定对应型号。千问环境配置可用 **POV_IMAGE_ENDPOINT** 指定请求地址。工作台按团队适配器、本次窗口配置、启动环境的顺序取配置。清除本次配置后恢复启动环境。未连接模型也可上传、预览指令、保存方案、查看历史和评估已有成片。

### 接入自有图像编辑服务

在仓库根目录或便携版 EXE 旁放置可信的 **pov_shift_model.py**，或用 **POV_STUDIO_ADAPTER** 指定绝对路径。实现 **render_view(image, instruction, reference)**，成功时返回 PIL Image，失败时抛出可读异常。

| 生成方式 | image | reference 与 reference_kind |
| --- | --- | --- |
| 几何引导整图编辑 `whole_frame` | 原图 | 重投影底图 `projection` |
| 左右肩蒙版补图 `geometry` | 重投影底图 | 黑白缺区蒙版 `mask` |
| 机位引导或直接提示 | 原图 | 内置或自定义机位参考，或者 `None` |

`instruction` 包含 `pipeline`、`prompt`、`note`、`method`、`preset` 及 `reference_kind`。自定义机位时 `preset` 为空。适配器在独立进程中运行。整图编辑保存完整返图，蒙版补图校验返图画幅并按蒙版合成。每个服务最多同时运行两项任务，支持取消、超时与重试。

## 直接提示对照与评估

在效果评估页选中已完成的镜头，发起 **生成直接提示对照**。后端沿用原图、目标机位、用户补充及同一模型。内置机位的对照发送原图与简短指令，自定义机位的两组都保留用户参考图。对照仅在评估页主动发起。

并排查看原图、直接提示成片与项目成片。在三张图中分别点击同一前景或远景，使用同步放大检查构图与细节。评语、结论和归一化坐标保存在 SQLite，也可导出 JSON。已有成片可用 **导入已有实验** 建立本地对照。各镜头记录其 pipeline、模型、耗时、指令及可用图像资源 ID。

## 项目结构与接口

| 位置 | 职责 |
| --- | --- |
| frontend/src/Workspace.tsx、frontend/src/Evaluation.tsx | 机位选择、画面预览、生成、新旧画面对照与评估 |
| studio/plans.py | 预设俯视图、生成方式选择与模型指令 |
| pov3d.py、studio/geometry.py | 相对深度、相机重投影、缺区蒙版和按蒙版合成 |
| outpaint.py、studio/provider.py | 万相异步调用、多服务商接口、团队适配器 |
| studio/api.py、studio/jobs.py、studio/store.py | 资源 API、后台任务、PNG 文件及 SQLite 持久化 |

`/api/plan` 返回指令 `prompt` 和生成方式 `pipeline`。创建与预览左右肩镜头时可提交 `masked_fill: true` 选择兼容蒙版补图，默认使用 `whole_frame`。`/api/shots/{id}/generate` 返回 202 并在后台执行。任务成功时，镜头记录的 `result` 指向成片。左右肩几何引导或蒙版补图任务另有 `projected` 与 `mask`，后两项的尺寸一致。图像通过 `/api/assets/{key}` 读取。完整接口契约见本地服务的 **/api/docs**。

### 测试与打包

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
cd frontend
npm.cmd run build
npm.cmd run test:e2e
cd ..
.\.venv\Scripts\python.exe -m pip install "PyInstaller>=6,<7"
.\scripts\build_windows.ps1
```

浏览器测试使用隔离数据目录和测试适配器，在回环地址启动临时服务。Windows 默认使用已安装的 Chrome，也可通过 **POV_BROWSER** 指定 Chromium 浏览器路径。打包脚本将前端资源、后端和 NumPy 依赖打入 **dist/POV-Shift-Studio.exe**。
