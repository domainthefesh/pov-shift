import { spawn } from "node:child_process";
import { once } from "node:events";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as sleep } from "node:timers/promises";

export async function launchTestServer(noAdapter = false) {
  const root = resolve("..");
  const python = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";
  const args = ["-u", "tests/studio_browser_server.py"];
  if (noAdapter) args.push("--no-adapter");
  const child = spawn(resolve(root, python), args, {
    cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
  });
  const output = createInterface({ input: child.stdout });
  const closed = once(child, "close");
  async function stop() {
    child.stdin.end();
    const timeout = setTimeout(() => child.kill(), 4000);
    try { await closed; } finally { clearTimeout(timeout); output.close(); }
  }
  try {
    const deadline = setTimeout(() => child.kill(), 15000);
    let address: string;
    try {
      address = await Promise.race([
        once(output, "line").then(([line]) => String(line)),
        closed.then(() => { throw Error("隔离测试服务启动失败"); }),
      ]);
    } finally { clearTimeout(deadline); }
    for (let i = 0; i < 60; i++) {
      try {
        if ((await fetch(address + "/api/config", { signal: AbortSignal.timeout(500) })).ok) {
          return { address, stop };
        }
      } catch { /* The socket may already be bound while the app initializes. */ }
      await sleep(100);
    }
    throw Error("隔离测试服务未就绪");
  } catch (error) {
    await stop();
    throw error;
  }
}

export default async function startTestServer() {
  const { address, stop } = await launchTestServer();
  process.env.POV_E2E_BASE = address;
  return stop;
}
