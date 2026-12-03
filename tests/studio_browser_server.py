"""Isolated browser-test server; assets, adapter and history live in a temporary directory."""
import os
from pathlib import Path
import sys
import socket
import threading
import tempfile

import uvicorn

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.api import create_app

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        adapter = root / "browser_fixture.py"
        adapter.write_text(
            "import time\nfrom PIL import Image\n"
            "def render_view(image, instruction, reference):\n"
            "    time.sleep(0.8)\n"
            "    if instruction['note'] == 'TEST-FAIL': raise ValueError('fixture failure')\n"
            "    if instruction.get('pipeline') == 'geometry':\n"
            "        assert instruction['reference_kind'] == 'mask' and reference.mode == 'L'\n"
            "        assert reference.size == image.size and reference.getextrema() == (0, 255)\n"
            "    elif instruction['pipeline'] == 'whole_frame':\n"
            "        assert instruction['reference_kind'] == 'projection' and reference.mode == 'RGB'\n"
            "        assert reference.size == image.size and reference.tobytes() != image.convert('RGB').tobytes()\n"
            "        return Image.new('RGB', (image.width + 7, image.height + 3), 'green')\n"
            "    elif instruction['method'] == 'guided':\n"
            "        assert reference is not None\n"
            "    return Image.new('RGB', image.size, 'green' if instruction['method']=='guided' else 'gray')\n",
            encoding="utf-8")
        os.environ["POV_STUDIO_ADAPTER"] = str(adapter)
        if "--no-adapter" in sys.argv:
            os.environ["POV_STUDIO_ADAPTER"] = str(root / "absent.py")
            os.environ["DASHSCOPE_API_KEY"] = ""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            print(f"http://127.0.0.1:{port}", flush=True)
            server = uvicorn.Server(uvicorn.Config(create_app(root/"data"), log_level="warning"))
            def shutdown_on_pipe_close():
                sys.stdin.buffer.read(1)
                server.should_exit = True
            threading.Thread(target=shutdown_on_pipe_close,daemon=True).start()
            server.run(sockets=[sock])
