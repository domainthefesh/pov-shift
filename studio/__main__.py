import argparse
from pathlib import Path
import sys
import json
import socket
import time
from urllib.request import ProxyHandler, build_opener


def studio_ready(url, timeout=.5):
    try:
        with build_opener(ProxyHandler({})).open(url + "api/config", timeout=timeout) as response:
            config = json.load(response)
            return config.get("service") == "pov-shift-studio" and "depth_ready" in config
    except (ValueError, OSError):
        return False


def open_when_ready(url):
    import webbrowser
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if studio_ready(url):
            webbrowser.open(url)
            return
        time.sleep(.15)


def main():
    if sys.argv[1:2] == ["--worker"]:
        from studio.provider import worker
        return worker(Path(sys.argv[2]))
    parser = argparse.ArgumentParser(description="POV Shift Studio")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--open", action=argparse.BooleanOptionalAction,
                        default=bool(getattr(sys, "frozen", False)))
    args = parser.parse_args()
    import uvicorn
    from studio.api import create_app
    port = 8095 if args.port is None else args.port
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    candidates = (port,) if args.port is not None else (port, 18095, 28095)
    for candidate in candidates:
        try:
            sock.bind(("127.0.0.1", candidate))
            break
        except OSError:
            link = f"http://127.0.0.1:{candidate}/"
            if studio_ready(link, timeout=2):
                sock.close()
                if args.open:
                    import webbrowser
                    webbrowser.open(link)
                return 0
    else:
        sock.close()
        parser.error("本地端口不可用，请通过 --port 指定其他端口。")
    port = sock.getsockname()[1]
    link = f"http://127.0.0.1:{port}/"
    print(f"POV Shift Studio  {link}  |  Ctrl+C to stop", flush=True)
    if args.open:
        import threading
        threading.Thread(target=open_when_ready,args=(link,),daemon=True).start()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, loop="asyncio",
                            http="h11", ws="none", log_config=None, access_log=False)
    with sock:
        uvicorn.Server(config).run(sockets=[sock])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
