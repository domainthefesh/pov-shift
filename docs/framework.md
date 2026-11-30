# POV Shift Studio 开发与使用

## 使用者与输入

普通用户提供一张原图并选择内置机位。内置机位有可见的俯视示意图，后端按照同一预设生成实际发送的 PNG。分镜或摄影用户可以上传自定义机位图；自定义参考决定镜头位置和朝向。两种流程都允许补充文字。程序会显示本次编辑指令，用户保存方案后可以在镜头记录中恢复。

用户点击生成时，机位引导模式向模型发送机位参考、原图及文字指令。模型负责生成图像；程序负责选用参考图、编排指令、管理任务和保存结果。内置示意图表达相机的相对位置，场景保留和生成质量需要用真实模型评估。

## 如何启动

已有 Windows 构建时运行仓库根目录的 `Start-Studio.cmd`，或双击 `dist/POV-Shift-Studio.exe`。启动器在本机运行 FastAPI 并打开浏览器。默认监听 `127.0.0.1:8095`。若默认端口被其他应用占用，会依次尝试 18095、28095。控制台会显示实际地址，服务可以响应后才自动打开浏览器。再次启动会打开已运行的工作室。控制台按 Ctrl+C 停止服务。

从源码开始时，在仓库根目录执行以下 PowerShell 命令。本机已用 Python 3.10、Node 24 验证。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-web.txt
cd frontend
npm.cmd ci
npm.cmd run build
cd ..
.\.venv\Scripts\python.exe -m studio --open
```

开发时可单独运行 `npm.cmd run dev`。Vite 会把 `/api` 请求代理到 8095 端口的后端。构建完成后由 FastAPI 同源提供编译资源和 API。源码版和默认放在仓库 dist 中的便携版都将数据存入项目下的 `.studio-data`。单独复制 EXE 时数据存入 EXE 旁的 `.studio-data`。可通过 `POV_STUDIO_DATA` 指定可写目录。每个数据目录同时使用一个服务实例。

## 连接真实图像模型

在工作台右上角点击 **模型待配置**，依次选择 **服务商** 和 **图像模型**，填写该服务商的 API Key，再点击 **应用配置**。阿里云百炼入口需要华北 2（北京）的密钥。OpenAI 使用平台 API Key，Google Gemini 使用 Google AI Studio 的 Gemini API Key。窗口内的“获取密钥”随服务商切换。保存配置只更新本地服务，首次点击 **生成新视角** 才会向所选服务发送请求。

三种服务均接收相同的有序输入。机位引导先发参考图、再发原图，并附上完整编辑指令。普通直接提示只传原图和文本。当用户指定自定义机位图时，对照也包含该参考图。[千问图像编辑](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api) · [OpenAI 图像编辑](https://developers.openai.com/api/docs/guides/image-generation) · [Gemini 图像编辑](https://ai.google.dev/gemini-api/docs/image-generation)

通过窗口输入的密钥仅在本地服务本次运行期间有效。刷新或关闭网页后可重新打开并继续使用。再次打开模型设置可以更换或清除密钥。退出工作室服务后需要重新填写。希望每次启动都自动配置时，可使用下方的环境变量或团队适配器。

**团队 A 的适配器。** 在仓库根目录（便携版为 EXE 旁边）放置可信的 `pov_shift_model.py`，或通过 `POV_STUDIO_ADAPTER` 指定绝对路径。函数入口是 `render_view(image, instruction, reference)`。它取代桌面实验中只能传入 shoulder 和 mode 的旧签名。

| 参数 | 数据 |
| --- | --- |
| image | 已按 EXIF 旋正的原图，PIL Image |
| instruction | 字典，含完整模型文字 prompt、用户补充 note、方法 method、机位 preset 和 reference_kind |
| reference | PIL 参考图；内置机位的直接提示对照使用 None |
| 返回 | 一张模型生成的 PIL Image；发生错误时抛出适合用户阅读的异常 |

reference_kind 可为 preset、custom 或 none。自定义参考生效时 preset 为 None。适配器需把 prompt 和收到的参考图实际用于模型调用。适配器独立进程执行，同一服务最多并行两项，支持取消与超时，服务中断后的任务会标记为可重试。提供给团队的 SDK 和权重由适配器维护。使用额外 Python 依赖时先在虚拟环境联调，发布便携版时再加入打包脚本。

**通过环境变量配置默认服务。** `POV_IMAGE_PROVIDER` 可设为 `qwen`（默认）、`openai` 或 `gemini`，分别使用 `DASHSCOPE_API_KEY`、`OPENAI_API_KEY` 或 `GEMINI_API_KEY`。可通过 `POV_IMAGE_MODEL` 指定对应的图像编辑型号。千问环境配置还支持用 `POV_IMAGE_ENDPOINT` 指定完整请求地址。工作室优先使用团队适配器，其次是本次窗口配置，再其次是启动环境。清除本次密钥会恢复启动配置。云端费用由所选服务商按账号计收。

没有模型配置时，仍可上传、预览指令、保存方案、查看历史、评估已有输出。状态“模型已配置”表示后端读到了适配器或密钥；连接错误或额度问题由实际调用返回。

## 团队评估

**直接提示**使用简短的目标视角描述及相同用户补充。**机位引导**增加相机示意、空间关系、保留场景和补全遮挡的指令。自定义参考是用户目标的一部分，因此两种方法都会收到它。第二次模型调用须在评估页主动发起。正常使用者只需生成一次。

在三个画面分别点击同一个前景或背景，使用同步 2×/4× 放大后做人工判断。结论、评语、归一化标记坐标保存到 SQLite，可导出含模型、指令、耗时和图像 ID 的 JSON。团队已经有两张真实输出时，评估页的“导入已有实验”可以建立独立的本地对照记录。

## 代码位置与验证

| 位置 | 职责 |
| --- | --- |
| frontend/src/Workspace.tsx | 原图上传、内置/自定义机位、补充文字、指令预览、生成与导出 |
| frontend/src/Evaluation.tsx | 三图标记、局部放大、判断和导出 |
| studio/api.py、studio/store.py | 输入校验、镜头/对照 API、图像文件及 SQLite 持久化 |
| studio/plans.py、studio/provider.py | 内置机位图、指令编排、团队模型与云端调用 |
| studio/jobs.py | 模型进程、排队、超时、取消和失败恢复 |

打开 `/api/docs` 可查看 API 契约。启动 B 端无需旧版几何实验。运行后端回归、浏览器验收及打包的命令如下。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_studio.py -v
cd frontend
npm.cmd run build
npm.cmd run test:e2e
cd ..
.\.venv\Scripts\python.exe -m pip install "PyInstaller>=6,<7"
.\scripts\build_windows.ps1
```

浏览器测试使用独立临时数据库与适配器，并在 系统分配的空闲回环端口启动临时服务。Windows 默认使用已安装的 Chrome，也可通过 `POV_BROWSER` 指定 Chromium 浏览器路径。测试输出只在隔离环境中产生。
