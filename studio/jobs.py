import asyncio
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
from time import monotonic

from .plans import PROJECTION_PIPELINES
from .provider import app_root, model_status, validate_pipeline


class Jobs:
    def __init__(self, store):
        self.store = store
        self.tasks = {}
        self.slots = asyncio.Semaphore(2)
        self.session_model = None

    def start(self, key):
        source, selected = model_status(self.session_model)
        if not selected:
            raise ValueError("尚未配置图像模型，可先保存镜头方案。")
        shot = self.store.shot(key)
        session = self.session_model if source == "session" else None
        env = session.worker_env() if session else os.environ.copy()
        if source != "adapter":
            validate_pipeline(env.get("POV_IMAGE_PROVIDER", "qwen"), selected, shot["pipeline"], bool(shot["reference"]))
        with self.store.connect() as db:
            changed = db.execute("""UPDATE shots SET state='queued',error=NULL,elapsed=NULL,provider=?
                          WHERE id=? AND state IN ('draft','failed','cancelled')""", (selected, key)).rowcount
        if not changed:
            raise ValueError("该任务当前状态不能再次开始。")
        task = asyncio.create_task(self.run(key, source, env))
        self.tasks[key] = task
        task.add_done_callback(lambda done: self.tasks.pop(key, None) if self.tasks.get(key) is done else None)

    async def cancel(self, key):
        task = self.tasks.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        with self.store.connect() as db:
            db.execute("UPDATE shots SET state='cancelled' WHERE id=? AND state IN ('queued','running')", (key,))

    async def run(self, key, model_source, env):
        start = monotonic()
        state, outputs, error = "cancelled", {}, None
        try:
            async with self.slots:
                shot = self.store.shot(key)
                with self.store.connect() as db:
                    db.execute("UPDATE shots SET state='running' WHERE id=?", (key,))
                with tempfile.TemporaryDirectory(prefix="pov-studio-") as tmp:
                    folder = Path(tmp)
                    args = {field: shot[field] for field in ("preset", "method", "note", "prompt", "pipeline")}
                    args["model_source"] = model_source
                    if model_source == "environment":
                        env["POV_IMAGE_MODEL"] = shot["provider"]
                    args["source_path"] = str(self.store.path(shot["source"]))
                    args["reference_path"] = str(self.store.path(shot["reference"])) if shot["reference"] else None
                    (folder/"request.json").write_text(json.dumps(args), encoding="utf-8")
                    command = [sys.executable]
                    if not getattr(sys, "frozen", False):
                        command += ["-m", "studio"]
                    proc = subprocess.Popen([*command, "--worker", tmp], cwd=app_root(),
                        env=env,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    try:
                        deadline = monotonic() + float(os.getenv("POV_JOB_TIMEOUT","150"))
                        while proc.poll() is None:
                            if monotonic() >= deadline:
                                raise asyncio.TimeoutError
                            await asyncio.sleep(.10)
                        code = proc.returncode
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            await asyncio.to_thread(proc.wait)
                    if code:
                        err = folder/"error.txt"
                        raise ValueError(err.read_text(encoding="utf-8") if err.exists() else "模型进程异常退出。")
                    stem = f"pov-{key[:8]}"
                    paths = {"result": (folder / "result.png", f"{stem}.png")}
                    if shot["pipeline"] in PROJECTION_PIPELINES:
                        paths.update({role: (folder / f"{role}.png", f"{stem}-{role}.png")
                                      for role in ("projected", "mask")})
                        observer = folder / "observer.png"
                        if observer.is_file():
                            paths["observer"] = (observer, f"{stem}-observer.png")
                    saving = asyncio.create_task(asyncio.to_thread(
                        self.store.accept_outputs, paths, independent_result=shot["pipeline"] == "whole_frame",
                    ))
                    try:
                        outputs = await asyncio.shield(saving)
                    except asyncio.CancelledError:
                        # Copying can already be underway. Finish safely before reclaiming the temporary folder.
                        outputs = await saving
                        state = "succeeded"
                        raise
                    state = "succeeded"
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            state, error = "failed", "模型等待超时，可以重试。"
        except Exception as exc:
            state, error = "failed", str(exc)[:800]
        finally:
            with self.store.connect() as db:
                db.execute("""UPDATE shots SET state=?,result=?,projected=?,mask=?,observer=?,error=?,elapsed=?
                              WHERE id=?""",
                           (state, outputs.get("result"), outputs.get("projected"), outputs.get("mask"),
                            outputs.get("observer"), error, round(monotonic()-start, 2), key))
