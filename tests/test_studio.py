import base64
import json
import os
import sqlite3
import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image, ImageChops

from studio.api import create_app
from studio.provider import BEIJING_ENDPOINT, cloud_edit


def png(color):
    data = BytesIO()
    Image.new("RGB", (48, 32), color).save(data, "PNG")
    return data.getvalue()


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.adapter = self.root / "model.py"
        self.env = patch.dict(os.environ, {"DASHSCOPE_API_KEY":"","POV_IMAGE_PROVIDER":"qwen","POV_IMAGE_MODEL":"","POV_STUDIO_ADAPTER":str(self.adapter)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = TestClient(create_app(self.root/"db"))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None,None,None)
        self.source = self.asset("blue")
        self.ref = self.asset("red")

    def asset(self, color):
        r = self.client.post("/api/assets", files={"file":("scene.png",png(color),"image/png")})
        self.assertEqual(r.status_code,201)
        return r.json()["id"]

    def shot(self, ref=None, *, preset="left", masked_fill=False):
        r = self.client.post("/api/shots", json={
            "source": self.source, "reference": ref, "preset": preset,
            "note": "保留门", "masked_fill": masked_fill,
        })
        self.assertEqual(r.status_code,201)
        return r.json()["id"]

    def wait(self, key):
        for _ in range(100):
            shot = self.client.get("/api/shots/"+key).json()
            if shot["state"] not in ("queued","running"):
                return shot
            time.sleep(.05)
        self.fail("job did not finish")

    def test_draft_without_provider_persists_and_rejects_bad_files(self):
        key=self.shot()
        self.assertIsNone(self.client.get("/api/config").json()["provider"])
        self.assertEqual(self.client.post(f"/api/shots/{key}/generate").status_code,503)
        draft=self.client.get("/api/shots/"+key).json()
        self.assertEqual(draft["state"],"draft")
        self.assertIn("保留门",draft["prompt"])
        self.assertEqual(self.client.post("/api/assets",files={"file":("fake.jpg",b"broken")}).status_code,422)
        self.assertEqual(self.client.post("/api/shots",json={"source":"missing"}).status_code,404)
        self.assertEqual(self.client.post("/api/plan",headers={"origin":"https://external.invalid"},json={}).status_code,403)
        with TestClient(create_app(self.root/"db")) as reopened:
            self.assertEqual(reopened.get("/api/shots/"+key).json()["source"],self.source)

    def test_session_model_is_private_and_reaches_the_worker(self):
        secret = "fixture-session-key"
        model = "qwen-image-2.0-pro"
        route = "/api/config/model"
        for body in ({"model": "unsupported", "api_key": secret}, {"api_key": secret + " x"}):
            reply = self.client.put(route, json=body)
            self.assertEqual(reply.status_code, 422)
            self.assertNotIn(secret, reply.text)
        saved = self.client.put(route, json={"model": model, "api_key": secret})
        self.assertEqual(saved.json()["model_source"], "session")
        self.assertNotIn(secret, saved.text)
        self.assertNotIn(secret, self.client.get("/api/config").text)
        self.assertEqual(os.environ["DASHSCOPE_API_KEY"], "")
        with TestClient(create_app(self.root/"other")) as other:
            self.assertIsNone(other.get("/api/config").json()["provider"])

        observed = {}
        def simulate_worker(command, *, env, **kwargs):
            folder = Path(command[-1])
            observed.update(env)
            request = (folder/"request.json").read_text(encoding="utf-8")
            self.assertNotIn(secret, request)
            self.assertEqual(json.loads(request)["pipeline"], "whole_frame")
            (folder/"result.png").write_bytes(png("red"))
            (folder/"projected.png").write_bytes(png("blue"))
            (folder/"mask.png").write_bytes(png("white"))
            return Mock(poll=lambda: 0, returncode=0)

        key = self.shot()
        with patch.dict(os.environ, {"POV_IMAGE_ENDPOINT": "https://wrong.invalid"}), \
             patch("studio.jobs.subprocess.Popen", side_effect=simulate_worker):
            self.assertEqual(self.client.post(f"/api/shots/{key}/generate").status_code, 202)
            self.assertEqual(self.client.delete(route).status_code, 200)
            shot = self.wait(key)
        self.assertEqual((shot["state"], shot["provider"]), ("succeeded", model), shot["error"])
        self.assertEqual((observed["DASHSCOPE_API_KEY"], observed["POV_IMAGE_MODEL"], observed["POV_IMAGE_ENDPOINT"]),
                         (secret, model, BEIJING_ENDPOINT))
        self.assertIsNone(self.client.get("/api/config").json()["provider"])
        with TestClient(create_app(self.root/"db")) as reopened:
            self.assertIsNone(reopened.get("/api/config").json()["provider"])

    def test_virtual_shoulder_uses_the_projection_saved_by_the_worker(self):
        self.adapter.write_text(
            "from PIL import Image\n"
            "def render_view(image, instruction, reference):\n"
            "    assert instruction['projection']['depth'] == 'depth-anything-v2-small'\n"
            "    assert reference.size == image.size\n"
            "    return Image.new('RGB', image.size, 'green')\n", encoding="utf-8")
        for preset in ("right", "left"):
            key = self.shot(preset=preset)
            response = self.client.post("/api/projections", json={"source": self.source, "preset": preset})
            self.assertEqual(response.status_code, 200, response.text[:160] if not response.is_success else "")
            self.assertEqual(self.client.post(f"/api/shots/{key}/generate").status_code, 202)
            shot = self.wait(key)
            self.assertEqual(shot["state"], "succeeded", shot["error"])
            self.assertTrue(shot["observer"])
            clean = self.client.get(f'/api/assets/{shot["result"]}').content
            route = f"/api/shots/{key}/shoulder.png"
            output = self.client.get(route, params={"download": True})
            self.assertEqual(output.status_code, 200, output.text[:160] if not output.is_success else "")
            self.assertEqual(output.headers["Content-Disposition"],
                             f'attachment; filename="pov-{preset}-shoulder.png"')
            with Image.open(BytesIO(clean)) as frame, Image.open(BytesIO(output.content)) as annotated:
                bounds = ImageChops.difference(frame, annotated).getbbox()
                self.assertEqual(annotated.size, frame.size)
                self.assertIsNotNone(bounds)
                if preset == "right":
                    self.assertLess(bounds[2], frame.width / 2)
                else:
                    self.assertGreater(bounds[0], frame.width / 2)
            self.assertEqual(self.client.get(f'/api/assets/{shot["result"]}').content, clean)
        imported = self.client.post("/api/comparisons/import", json={
            "source": self.source, "preset": "left", "guided": self.source, "direct": self.ref,
        }).json()
        self.assertEqual(self.client.get(f'/api/shots/{imported["id"]}/shoulder.png').status_code, 409)

    def test_virtual_shoulder_rejects_draft_first_person_and_direct_comparison(self):
        draft = self.shot(preset="right")
        self.assertEqual(self.client.get(f"/api/shots/{draft}/shoulder.png").status_code, 409)
        custom = self.shot(self.ref, preset="right")
        self.assertEqual(self.client.get(f"/api/shots/{custom}/shoulder.png").status_code, 422)
        completed = self.client.post("/api/comparisons/import", json={
            "source": self.source, "preset": "first", "guided": self.source, "direct": self.ref,
        }).json()
        self.assertEqual(self.client.get(f'/api/shots/{completed["id"]}/shoulder.png').status_code, 422)
        direct = next(shot for shot in self.client.get("/api/shots").json() if shot["parent"] == completed["id"])
        self.assertEqual(self.client.get(f'/api/shots/{direct["id"]}/shoulder.png').status_code, 422)

    def test_multiple_editing_protocols(self):
        from studio.provider import SessionModel, jpeg_bytes
        source = Image.new("RGB", (36, 32), "blue")
        guide = Image.new("RGB", (24, 16), "red")
        encoded = base64.b64encode(png("green")).decode()
        for vendor, model in (("openai", "gpt-image-2"), ("gemini", "gemini-3.1-flash-image"),
                              ("qwen", "qwen-image-2.0"), ("wanx", "wan2.7-image")):
            settings = {"vendor": vendor, "model": model, "api_key": "fixture-token"}
            self.assertEqual(self.client.put("/api/config/model", json=settings).json()["cloud_vendor"], vendor)
            with patch.dict(os.environ, SessionModel(**settings).worker_env()), patch("studio.provider.httpx.Client") as factory:
                http = factory.return_value.__enter__.return_value
                reply = http.post.return_value
                reply.is_success = True
                if vendor == "openai":
                    reply.json.return_value = {"data": [{"b64_json": encoded}]}
                elif vendor == "gemini":
                    reply.json.return_value = {"steps": [{"type": "model_thought", "content": []},
                        {"type": "model_output", "content": [{"type": "image", "data": encoded}]}]}
                else:
                    reply.json.return_value = {"output": {"choices": [{"message": {
                        "content": [{"image": "https://provider.example/image.png"}]}}]}}
                    http.get.return_value.is_success = True
                    http.get.return_value.content = png("green")
                for ref in (guide, None):
                    output = cloud_edit(source, ref, "调整机位")
                    self.assertEqual(output.size, (48, 32))
                    args = http.post.call_args.kwargs
                    expected = ([jpeg_bytes(guide)] if ref is not None else []) + [jpeg_bytes(source)]
                    if vendor == "openai":
                        self.assertEqual(http.post.call_args.args[0], "https://api.openai.com/v1/images/edits")
                        self.assertEqual(args["headers"]["Authorization"], "Bearer fixture-token")
                        self.assertEqual(args["data"]["prompt"], "调整机位")
                        self.assertEqual([value[1] for field, value in args["files"] if field == "image[]"], expected)
                    elif vendor == "gemini":
                        self.assertEqual(http.post.call_args.args[0], "https://generativelanguage.googleapis.com/v1beta/interactions")
                        self.assertEqual(args["headers"]["x-goog-api-key"], "fixture-token")
                        inputs = args["json"]["input"]
                        self.assertEqual(inputs[-1], {"type": "text", "text": "调整机位"})
                        self.assertEqual([base64.b64decode(i["data"]) for i in inputs[:-1]], expected)
                    else:
                        self.assertEqual(http.post.call_args.args[0], BEIJING_ENDPOINT)
                        self.assertEqual(args["headers"]["Authorization"], "Bearer fixture-token")
                        self.assertEqual(args["json"]["model"], model)
                        inputs = args["json"]["input"]["messages"][0]["content"]
                        self.assertEqual(inputs[-1], {"text": "调整机位"})
                        self.assertEqual([base64.b64decode(i["image"].split(",")[1]) for i in inputs[:-1]], expected)
                        self.assertEqual("prompt_extend" in args["json"]["parameters"], vendor == "qwen")
                reply.json.return_value = {}
                with self.assertRaisesRegex(ValueError, "没有返回.*结果图"):
                    cloud_edit(source, None, "调整机位")

        invalid = self.client.put("/api/config/model", json={**settings, "vendor": "openai"})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("fixture-token", invalid.text)

    def test_session_switches_away_from_environment_and_restores_it(self):
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "fixture-env"}):
            saved = self.client.put("/api/config/model", json={
                "vendor": "gemini", "model": "gemini-3-pro-image", "api_key": "fixture-session"})
            self.assertEqual(saved.json()["cloud_vendor"], "gemini")
            restored = self.client.delete("/api/config/model").json()
            self.assertEqual((restored["model_source"], restored["cloud_vendor"]), ("environment", "qwen"))

    def test_external_configuration_takes_priority(self):
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-env"}):
            self.assertEqual(self.client.get("/api/config").json()["model_source"], "environment")
            self.adapter.touch()
            self.assertEqual(self.client.get("/api/config").json()["model_source"], "adapter")
            self.assertEqual(self.client.put("/api/config/model", json={"api_key": "test-session"}).status_code, 409)

    def test_whole_frame_shots_pass_original_and_directional_projection(self):
        self.adapter.write_text(
            "from PIL import Image\n"
            "def render_view(image, instruction, reference):\n"
            "    assert instruction['pipeline'] == 'whole_frame'\n"
            "    assert instruction['reference_kind'] == 'projection'\n"
            "    assert image.getpixel((0, 0)) == (0, 0, 255)\n"
            "    assert reference.mode == 'RGB' and reference.tobytes() != image.tobytes()\n"
            "    name = {'left':'左肩后方', 'right':'右肩后方'}[instruction['preset']]\n"
            "    assert name in instruction['prompt'] and '保留门' in instruction['prompt']\n"
            "    reference.paste('yellow', (0, 0, *reference.size))\n"
            "    return Image.new('RGB', (80, 52), 'red')\n",
            encoding="utf-8",
        )
        projections = {}
        for preset in ("left", "right"):
            with self.subTest(preset=preset):
                preview = self.client.post("/api/plan", json={"preset": preset, "note": "保留门"}).json()
                key = self.shot(preset=preset)
                draft = self.client.get(f"/api/shots/{key}").json()
                self.assertEqual((draft["pipeline"], draft["prompt"]), (preview["pipeline"], preview["prompt"]))
                self.assertEqual(draft["pipeline"], "whole_frame")
                self.assertEqual(self.client.post(f"/api/shots/{key}/generate").status_code, 202)
                shot = self.wait(key)
                self.assertEqual(shot["state"], "succeeded", shot["error"])
                images = {}
                for role in ("projected", "mask", "result"):
                    reply = self.client.get(f"/api/assets/{shot[role]}")
                    self.assertEqual(reply.status_code, 200)
                    with Image.open(BytesIO(reply.content)) as image:
                        images[role] = image.copy()
                projections[preset] = images["projected"].tobytes()
                self.assertEqual(images["projected"].size, images["mask"].size)
                self.assertEqual(images["mask"].getextrema(), (0, 255))
                self.assertTrue(all(color in {(0, 0, 0), (0, 0, 255)}
                                    for _, color in images["projected"].getcolors()))
                self.assertEqual(images["result"].size, (80, 52))
                self.assertEqual(images["result"].getcolors(), [(80 * 52, (255, 0, 0))])
        self.assertEqual(set(projections), {"left", "right"})
        self.assertNotEqual(projections["left"], projections["right"])

    def test_masked_fill_requires_a_builtin_shoulder_preset(self):
        for body in ({"preset": "first"}, {"preset": "right", "reference": self.ref}):
            options = {**body, "masked_fill": True}
            self.assertEqual(self.client.post("/api/plan", json=options).status_code, 422)
            self.assertEqual(self.client.post("/api/shots", json={**options, "source": self.source}).status_code, 422)
        guided = self.client.post("/api/plan", json={"preset": "first"}).json()
        self.assertEqual(guided["pipeline"], "guided")
        self.assertIn("主要人物的眼位", guided["prompt"])

    def test_geometry_job_locks_pixels_and_keeps_baseline_direct(self):
        self.adapter.write_text(
            "from PIL import Image\n"
            "def render_view(image, instruction, reference):\n"
            "    if instruction['method'] == 'direct':\n"
            "        assert instruction['pipeline'] == 'direct' and reference is None\n"
            "        return Image.new('RGB', image.size, 'red')\n"
            "    assert instruction['pipeline'] == 'geometry' and instruction['reference_kind'] == 'mask'\n"
            "    assert instruction['preset'] == 'left' and '保留门' in instruction['prompt']\n"
            "    assert reference.mode == 'L' and reference.getextrema() == (0,255)\n"
            "    image.paste('yellow', (0, 0, *image.size))\n"
            "    return Image.new('RGB', image.size, 'red')\n",
            encoding="utf-8")
        preview = self.client.post("/api/plan", json={
            "preset": "left", "note": "保留门", "masked_fill": True,
        }).json()
        key = self.shot(masked_fill=True)
        draft = self.client.get(f"/api/shots/{key}").json()
        self.assertEqual((draft["pipeline"], draft["prompt"]), (preview["pipeline"], preview["prompt"]))
        self.assertEqual(preview["pipeline"], "geometry")
        self.assertEqual(self.client.post(f"/api/shots/{key}/generate").status_code, 202)
        shot = self.wait(key)
        self.assertEqual(shot["state"], "succeeded", shot["error"])
        images = {}
        for role in ("projected", "mask", "result"):
            reply = self.client.get(f"/api/assets/{shot[role]}")
            self.assertEqual(reply.status_code, 200)
            with Image.open(BytesIO(reply.content)) as img:
                images[role] = img.copy()
        expected = Image.composite(Image.new("RGB", images["result"].size, "red"),
                                   images["projected"], images["mask"])
        self.assertEqual(images["result"].tobytes(), expected.tobytes())
        self.assertTrue(all(color in {(0, 0, 0), (0, 0, 255)}
                            for _, color in images["projected"].getcolors()))
        direct = self.client.post(f"/api/shots/{key}/baseline").json()
        outgoing = self.wait(direct["id"])
        self.assertEqual((outgoing["state"], outgoing["pipeline"], outgoing["parent"]),
                         ("succeeded", "direct", key), outgoing["error"])
        self.assertIsNone(outgoing["projected"])
        self.assertIsNone(outgoing["mask"])

    def test_old_sqlite_history_preserves_guided_and_direct_meaning(self):
        legacy = self.root / "legacy"
        legacy.mkdir()
        with sqlite3.connect(legacy / "studio.sqlite3") as db:
            db.executescript("""
                CREATE TABLE shots(
                    id TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES assets(id),
                    reference TEXT REFERENCES assets(id), preset TEXT NOT NULL, note TEXT NOT NULL,
                    prompt TEXT NOT NULL, method TEXT NOT NULL, parent TEXT REFERENCES shots(id),
                    state TEXT NOT NULL, result TEXT REFERENCES assets(id), error TEXT,
                    provider TEXT, elapsed REAL, created TEXT NOT NULL, review TEXT);
                INSERT INTO shots(id, source, preset, note, prompt, method, parent, state, created)
                    VALUES('original', 'asset', 'left', '', 'Plan A', 'guided', NULL, 'draft', '2026-12-01'),
                          ('baseline', 'asset', 'left', '', 'Plan B', 'direct', 'original', 'draft', '2026-12-01');
            """)
        with TestClient(create_app(legacy)) as app:
            with app.app.state.store.connect() as db:
                db.execute("INSERT INTO assets VALUES('asset', 'scene.png', 48, 32)")
            shots = {shot["id"]: shot for shot in app.get("/api/shots").json()}
        self.assertEqual(shots["original"]["pipeline"], "guided")
        self.assertEqual(shots["baseline"]["pipeline"], "direct")
        self.assertIsNone(shots["original"]["projected"])
        self.assertIsNone(shots["original"]["mask"])

    def test_wanx_native_edit_protocol_and_pipeline_compatibility(self):
        from studio.provider import WANX_MODEL, wanx_mask_edit

        route = "/api/config/model"
        settings = {"vendor": "wanx", "model": WANX_MODEL, "api_key": "fixture-wanx"}
        self.assertEqual(self.client.put(route, json=settings).json()["cloud_vendor"], "wanx")
        for body in ({"preset": "first"}, {"preset": "right", "reference": self.ref}):
            shot = self.client.post("/api/shots", json={**body, "source": self.source}).json()
            self.assertEqual(shot["pipeline"], "guided")
            reply = self.client.post(f"/api/shots/{shot['id']}/generate")
            self.assertEqual(reply.status_code, 422, reply.text)
            self.assertIn("第一人称和自定义机位", reply.json()["detail"])
            self.assertEqual(self.client.get(f"/api/shots/{shot['id']}").json()["state"], "draft")
        default_shot = self.shot(preset="right")
        reply = self.client.post(f"/api/shots/{default_shot}/generate")
        self.assertEqual(reply.status_code, 422)
        self.assertIn("整图编辑", reply.json()["detail"])
        legacy_shot = self.shot(preset="right", masked_fill=True)
        self.assertEqual(self.client.get(f"/api/shots/{legacy_shot}").json()["pipeline"], "geometry")
        source = Image.new("RGB", (48, 32), "blue")
        mask = Image.new("L", source.size)
        mask.paste(255, (0, 0, 24, 32))
        with patch.dict(os.environ, {"POV_IMAGE_PROVIDER": "wanx", "POV_IMAGE_MODEL": WANX_MODEL}), \
             patch("outpaint.request_json", return_value={"output": {"task_id": "test"}}) as request, \
             patch("outpaint.poll_result", return_value="https://example.invalid/image.png") as poll, \
             patch("outpaint.download", return_value=source) as download:
            wanx_mask_edit(source, mask, "保留门")
            payload = request.call_args.args[2]
            self.assertEqual(payload["model"], WANX_MODEL)
            inputs = payload["input"]
            self.assertEqual(inputs["function"], "description_edit_with_mask")
            self.assertIn("保留门", inputs["prompt"])
            decoded = [Image.open(BytesIO(base64.b64decode(inputs[field].split(",")[1])))
                       for field in ("base_image_url", "mask_image_url")]
            self.assertEqual([img.size for img in decoded], [(768, 512), (768, 512)])
            self.assertEqual(decoded[1].getextrema(), (0, 255))
            self.assertEqual(request.call_args.kwargs["extra_headers"], {"X-DashScope-Async": "enable"})
            poll.assert_called_once_with("test")
            download.assert_called_once()
            cloud_edit(source, None, "按目标机位修改图片")
            inputs = request.call_args.args[2]["input"]
            self.assertEqual(inputs["function"], "description_edit")
            self.assertNotIn("mask_image_url", inputs)

    def test_custom_guide_and_text_reach_both_methods(self):
        self.adapter.write_text(
            "def render_view(image, instruction, reference):\n"
            "    assert reference.getpixel((0,0)) == (255,0,0)\n"
            "    assert instruction['reference_kind']=='custom' and instruction['preset'] is None\n"
            "    assert instruction['note'] in instruction['prompt']\n"
            "    return image.copy()\n",encoding="utf-8")
        key=self.shot(self.ref)
        self.assertEqual(self.client.post(f"/api/shots/{key}/generate").status_code,202)
        self.assertEqual(self.wait(key)["state"],"succeeded")
        direct=self.client.post(f"/api/shots/{key}/baseline").json()["id"]
        self.assertEqual(self.wait(direct)["state"],"succeeded")
        self.assertEqual(self.client.post(f"/api/shots/{key}/baseline").json()["id"],direct)
        record={"baseline":direct,"verdict":"接近","note":"背景稳定","points":{"source":{"near":[.3,.4]}}}
        self.assertEqual(self.client.put(f"/api/shots/{key}/review",json=record).json()["review"],record)
        record["points"]["source"]["near"]=[1.2,.2]
        self.assertEqual(self.client.put(f"/api/shots/{key}/review",json=record).status_code,422)

    def test_cancel_failure_and_retry(self):
        self.adapter.write_text("import time\ndef render_view(*args): time.sleep(10)",encoding="utf-8")
        key=self.shot()
        self.client.post(f"/api/shots/{key}/generate")
        self.assertEqual(self.client.post(f"/api/shots/{key}/cancel").json()["state"],"cancelled")
        self.adapter.write_text("def render_view(*args): raise ValueError('test error')",encoding="utf-8")
        self.client.post(f"/api/shots/{key}/generate")
        outcome=self.wait(key)
        self.assertEqual((outcome["state"],outcome["error"]),("failed","test error"))

    def test_cloud_request_contains_original_reference_and_text(self):
        from unittest.mock import MagicMock
        client=MagicMock()
        client.post.return_value.is_success=True
        client.post.return_value.json.return_value={"output":{"choices":[{"message":{"content":[{"image":"https://example.invalid/output"}]}}]}}
        client.get.return_value.content=png("green")
        with patch("studio.provider.httpx.Client") as factory:
            factory.return_value.__enter__.return_value=client
            result=cloud_edit(Image.new("RGB",(48,32),"blue"),Image.new("RGB",(32,16),"red"),"用户说明")
        pieces=client.post.call_args.kwargs["json"]["input"]["messages"][0]["content"]
        self.assertEqual(len(pieces),3)
        self.assertNotEqual(pieces[0]["image"],pieces[1]["image"])
        self.assertEqual(pieces[2],{"text":"用户说明"})
        self.assertEqual(result.size,(48,32))
