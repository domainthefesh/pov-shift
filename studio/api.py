import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
import sys
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .depth import model_available
from .geometry import project_with_details
from .jobs import Jobs
from .plans import PRESETS, build_plan, catalog, guide_png
from .provider import VENDORS, SessionModel, app_root, model_status, uses_legacy_mask
from .shoulder import png_bytes, shoulder_png, with_observer
from .store import MAX_BYTES, Store


class Plan(BaseModel):
    preset: Literal["right", "left", "first"] = "right"
    note: str = Field(default="", max_length=800)
    reference: str | None = None
    masked_fill: bool = False


class NewShot(Plan):
    source: str


class ProjectionRequest(BaseModel):
    source: str
    preset: Literal["left", "right"]


class Imported(NewShot):
    direct: str
    guided: str


class Assessment(BaseModel):
    baseline: str
    verdict: Literal["待判断","引导更符合","直接提示更符合","接近","无法判断"]
    note: str = Field(max_length=1600)
    points: dict[str, dict[str, tuple[float, float]]] = Field(default_factory=dict)


def create_app(data=None, web=None):
    local = app_root()
    if local.name == "dist" and (local.parent/"frontend"/"package.json").is_file():
        local = local.parent
    root = Path(data or os.getenv("POV_STUDIO_DATA") or local/".studio-data").resolve()
    resources = Path(getattr(sys, "_MEIPASS", app_root()))
    webroot = Path(web or resources/"frontend"/"dist")

    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(root)
        jobs = app.state.jobs = Jobs(app.state.store)
        yield
        await asyncio.gather(*(jobs.cancel(key) for key in list(jobs.tasks)))

    app = FastAPI(title="POV Shift Studio", version="1.1", lifespan=lifespan, docs_url="/api/docs")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost","127.0.0.1","testserver","[::1]"])

    @app.middleware("http")
    async def local_writes(request, call_next):
        if request.method not in {"GET","HEAD","OPTIONS"} and request.headers.get("origin"):
            origin = urlsplit(request.headers["origin"])
            if (origin.hostname not in {"127.0.0.1","localhost","::1"} or
                (request.url.path == "/api/config/model" and
                 (origin.scheme, origin.netloc) != (request.url.scheme, request.url.netloc))):
                return JSONResponse({"detail":"仅接受本机工作室提交。"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        if request.url.path == "/api/config/model":
            return JSONResponse({"detail": "请填写所选服务商的 API Key，并选择该服务商支持的图像型号。"}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse({"detail":str(exc.args[0])}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        return JSONResponse({"detail":str(exc)}, status_code=422)

    def store():
        return app.state.store

    def view(shot):
        return {**shot, "source_name":store().asset(shot["source"])["name"],
                "review":json.loads(shot["review"]) if shot["review"] else None}

    @app.get("/api/config")
    def config():
        session = app.state.jobs.session_model
        source, name = model_status(session)
        vendor = session.vendor if source == "session" else os.getenv("POV_IMAGE_PROVIDER", "qwen")
        return {"service":"pov-shift-studio", "presets":catalog(), "provider":name,
                "model_source":source, "cloud_vendor": vendor if source in {"session","environment"} else None,
                "vendors":VENDORS, "max_mb":16, "depth_ready":model_available(),
                "legacy_mask":uses_legacy_mask(vendor, name)}

    @app.put("/api/config/model")
    async def configure_model(settings: SessionModel):
        if model_status()[0] == "adapter":
            raise HTTPException(409, "工作室当前使用团队适配器。")
        key = settings.api_key.get_secret_value()
        if not (1 <= len(key) <= 512 and key.isascii() and key.isprintable() and not any(c.isspace() for c in key)):
            raise HTTPException(422, "API Key 必须是完整的一行，请检查空格或换行。")
        app.state.jobs.session_model = settings
        return config()

    @app.delete("/api/config/model")
    async def clear_model():
        app.state.jobs.session_model = None
        return config()

    @app.get("/api/presets/{key}/guide.png")
    def preset_guide(key: str):
        if key not in PRESETS:
            raise HTTPException(404)
        return Response(guide_png(key), media_type="image/png")

    @app.post("/api/assets", status_code=201)
    async def upload(file: UploadFile = File(...)):
        try:
            data = await file.read(MAX_BYTES+1)
            return await run_in_threadpool(store().save_bytes, data, file.filename or "原图")
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
            raise HTTPException(422, "无法解码图片，请使用 JPG、PNG 或 WebP。")
        finally:
            await file.close()

    @app.get("/api/assets/{key}")
    def asset(key: str, download: bool = False):
        item = store().asset(key)
        name = Path(item["name"]).stem + ".png"
        return FileResponse(store().path(key), media_type="image/png", filename=name if download else None)

    @app.post("/api/plan")
    def plan(p: Plan):
        if p.reference:
            store().asset(p.reference)
        return build_plan(p.preset, p.note, bool(p.reference), masked_fill=p.masked_fill)

    @app.post("/api/projections")
    def preview_projection(p: ProjectionRequest):
        if not model_available():
            raise HTTPException(503, "请先安装本地深度模型。")
        store().asset(p.source)
        with Image.open(store().path(p.source)) as source:
            projection = project_with_details(source, p.preset)
        preview = (with_observer(projection.image, projection.observer)
                   if projection.observer is not None else projection.image)
        return Response(png_bytes(preview), media_type="image/png")

    @app.post("/api/shots", status_code=201)
    def make(p: NewShot):
        plan = build_plan(p.preset, p.note, bool(p.reference), masked_fill=p.masked_fill)
        return view(store().create(p.source, p.reference, p.preset, p.note, **plan))

    @app.get("/api/shots")
    def listing():
        with store().connect() as db:
            rows = db.execute("""SELECT shots.*, assets.name AS source_name FROM shots
                                JOIN assets ON assets.id=shots.source ORDER BY shots.created DESC""").fetchall()
        return [{**dict(row),"review":json.loads(row["review"]) if row["review"] else None} for row in rows]

    @app.get("/api/shots/{key}")
    def get_shot(key: str):
        return view(store().shot(key))

    @app.get("/api/shots/{key}/shoulder.png")
    def shoulder(key: str, download: bool = False):
        shot = store().shot(key)
        if shot["method"] != "guided" or shot["preset"] not in {"left", "right"} or shot["reference"]:
            raise HTTPException(422, "虚拟肩膀仅用于内置左右肩机位。")
        if shot["state"] != "succeeded" or not shot["result"]:
            raise HTTPException(409, "请先生成镜头成片。")
        if not shot["observer"]:
            raise HTTPException(409, "这条记录没有肩部投影，请重新生成镜头。")
        path, observer = (store().path(shot[field]) for field in ("result", "observer"))
        if not path.is_file() or not observer.is_file():
            raise HTTPException(404, "找不到镜头成片或肩部投影。")
        filename = f'pov-{shot["preset"]}-shoulder.png'
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if download else None
        return Response(shoulder_png(path, observer), media_type="image/png", headers=headers)

    @app.post("/api/shots/{key}/generate", status_code=202)
    async def generate(key: str):
        store().shot(key)
        if not model_status(app.state.jobs.session_model)[0]:
            raise HTTPException(503, "模型待连接，当前方案可以保存和查看。")
        app.state.jobs.start(key)
        return view(store().shot(key))

    @app.post("/api/shots/{key}/cancel")
    async def cancel(key: str):
        store().shot(key)
        await app.state.jobs.cancel(key)
        return view(store().shot(key))

    @app.post("/api/shots/{key}/baseline", status_code=202)
    async def baseline(key: str):
        parent = store().shot(key)
        if parent["method"] != "guided" or parent["state"] != "succeeded":
            raise HTTPException(409, "请先完成引导生成。")
        with store().connect() as db:
            existing = db.execute("SELECT id FROM shots WHERE parent=? ORDER BY created DESC LIMIT 1", (key,)).fetchone()
        shot = store().shot(existing["id"]) if existing else None
        if shot and shot["state"] in {"queued", "running", "succeeded"}:
            return view(shot)
        _, selected = model_status(app.state.jobs.session_model)
        if not selected:
            raise HTTPException(503, "模型待连接。")
        if parent["provider"] not in {None, "外部导入", selected}:
            raise HTTPException(409, "请切换回生成引导成片时使用的模型，再生成对照图。")
        if shot is None:
            plan = build_plan(parent["preset"], parent["note"], bool(parent["reference"]), "direct")
            shot = store().create(parent["source"], parent["reference"], parent["preset"], parent["note"],
                                  method="direct", parent=key, **plan)
        app.state.jobs.start(shot["id"])
        return view(store().shot(shot["id"]))

    @app.post("/api/comparisons/import", status_code=201)
    def imported(p: Imported):
        return view(store().import_pair(p.source,p.preset,p.note,p.guided,p.direct))

    @app.put("/api/shots/{key}/review")
    def review(key: str, body: Assessment):
        baseline = store().shot(body.baseline)
        if baseline["parent"] != key or baseline["state"] != "succeeded":
            raise HTTPException(409, "对照结果与本次镜头不匹配。")
        for role, marks in body.points.items():
            if role not in {"source","guided","direct"} or any(
                k not in {"near","far"} or not all(0 <= v <= 1 for v in xy) for k,xy in marks.items()):
                raise HTTPException(422, "标记坐标无效。")
        with store().connect() as db:
            db.execute("UPDATE shots SET review=? WHERE id=?", (body.model_dump_json(),key))
        return view(store().shot(key))

    if webroot.is_dir():
        app.mount("/", StaticFiles(directory=webroot,html=True), name="studio")
    return app
