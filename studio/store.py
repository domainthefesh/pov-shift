from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import sqlite3
import shutil
from uuid import uuid4

from PIL import Image, ImageOps

MAX_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 24_000_000


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.files = self.root / "images"
        self.files.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS assets(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, width INTEGER, height INTEGER);
                CREATE TABLE IF NOT EXISTS shots(
                    id TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES assets(id),
                    reference TEXT REFERENCES assets(id), preset TEXT NOT NULL, note TEXT NOT NULL,
                    prompt TEXT NOT NULL, method TEXT NOT NULL, parent TEXT REFERENCES shots(id),
                    state TEXT NOT NULL, result TEXT REFERENCES assets(id), error TEXT,
                    provider TEXT, elapsed REAL, created TEXT NOT NULL, review TEXT,
                    pipeline TEXT NOT NULL DEFAULT 'guided',
                    projected TEXT REFERENCES assets(id), mask TEXT REFERENCES assets(id),
                    observer TEXT REFERENCES assets(id));
                CREATE INDEX IF NOT EXISTS shot_parent ON shots(parent);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(shots)")}
            if "pipeline" not in columns:
                db.execute("ALTER TABLE shots ADD COLUMN pipeline TEXT NOT NULL DEFAULT 'guided'")
            db.execute("UPDATE shots SET pipeline='direct' WHERE method='direct' AND pipeline='guided'")
            for name in ("projected", "mask", "observer"):
                if name not in columns:
                    db.execute(f"ALTER TABLE shots ADD COLUMN {name} TEXT REFERENCES assets(id)")
            db.execute("UPDATE shots SET state='failed', error='服务曾重启，请重试。' WHERE state IN ('running','queued')")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.root / "studio.sqlite3", timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def asset(self, key):
        with self.connect() as db:
            row = db.execute("SELECT * FROM assets WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("找不到图片")
        return {**dict(row), "url": f"/api/assets/{key}"}

    def save_bytes(self, data, name):
        if len(data) > MAX_BYTES:
            raise ValueError("文件超过 16 MB。")
        with Image.open(BytesIO(data)) as raw:
            if raw.format not in {"JPEG", "PNG", "WEBP"} or raw.width*raw.height > MAX_PIXELS:
                raise ValueError("请选择不超过 2400 万像素的 JPG、PNG 或 WebP 图片。")
            image = ImageOps.exif_transpose(raw)
            image = image.convert("RGBA" if image.has_transparency_data else "RGB")
            return self.save_image(image, name)

    def save_image(self, image, name):
        key = uuid4().hex
        path = self.path(key)
        try:
            image.save(path, "PNG")
            with self.connect() as db:
                db.execute("INSERT INTO assets VALUES(?,?,?,?)",
                           (key, Path(name).name[:200], *image.size))
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return self.asset(key)

    def path(self, key):
        return self.files / f"{key}.png"

    def accept_outputs(self, outputs, *, independent_result=False):
        """Store all PNGs from a worker as a group at full resolution."""
        keys = {}
        size = None
        try:
            with self.connect() as db:
                for role, (path, name) in outputs.items():
                    with Image.open(path) as image:
                        image_size = image.size
                        if image.format != "PNG" or image.width * image.height > MAX_PIXELS:
                            raise ValueError("模型输出必须是符合尺寸限制的 PNG。")
                        if role != "result" or not independent_result:
                            if size is not None and image_size != size:
                                raise ValueError("几何中间图与需要拼接的模型成片必须尺寸一致。")
                            size = image_size
                    key = keys[role] = uuid4().hex
                    shutil.copyfile(path, self.path(key))
                    db.execute("INSERT INTO assets VALUES(?,?,?,?)", (key, name, *image_size))
        except Exception:
            for key in keys.values():
                self.path(key).unlink(missing_ok=True)
            raise
        return keys

    def shot(self, key):
        with self.connect() as db:
            row = db.execute("SELECT * FROM shots WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("找不到该镜头")
        return dict(row)

    def create(self, source, reference, preset, note, prompt, method="guided", parent=None,
               *, pipeline="guided"):
        self.asset(source)
        if reference:
            self.asset(reference)
        key = uuid4().hex
        with self.connect() as db:
            db.execute("""INSERT INTO shots(id,source,reference,preset,note,prompt,method,parent,state,created,pipeline)
                          VALUES(?,?,?,?,?,?,?,?,'draft',?,?)""",
                       (key, source, reference, preset, note, prompt, method, parent, now(), pipeline))
        return self.shot(key)

    def import_pair(self, source, preset, note, guided_result, direct_result):
        for key in (source, guided_result, direct_result):
            self.asset(key)
        guided, direct = uuid4().hex, uuid4().hex
        with self.connect() as db:
            db.executemany("""INSERT INTO shots(id,source,preset,note,prompt,method,parent,state,result,provider,created,pipeline)
                              VALUES(?,?,?,?,'外部真实输出，提示词未记录。',?,?,'succeeded',?,'外部导入',?,?)""",
                           [(guided,source,preset,note,"guided",None,guided_result,now(),"guided"),
                            (direct,source,preset,note,"direct",guided,direct_result,now(),"direct")])
        return self.shot(guided)
