import os
import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image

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
        self.env = patch.dict(os.environ, {"DASHSCOPE_API_KEY":"","POV_STUDIO_ADAPTER":str(self.adapter)})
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

    def shot(self, ref=None):
        r = self.client.post("/api/shots",json={"source":self.source,"reference":ref,"preset":"left","note":"保留门"})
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
            self.assertNotIn(secret, (folder/"request.json").read_text(encoding="utf-8"))
            (folder/"result.png").write_bytes(png("red"))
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

    def test_external_configuration_takes_priority(self):
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-env"}):
            self.assertEqual(self.client.get("/api/config").json()["model_source"], "environment")
            self.adapter.touch()
            self.assertEqual(self.client.get("/api/config").json()["model_source"], "adapter")
            self.assertEqual(self.client.put("/api/config/model", json={"api_key": "test-session"}).status_code, 409)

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
