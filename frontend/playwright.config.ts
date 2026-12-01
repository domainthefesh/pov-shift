import { defineConfig } from "@playwright/test";
import { existsSync } from "node:fs";
const win = process.platform === "win32";
const browser =
  process.env.POV_BROWSER ||
  (win && existsSync("C:/Program Files/Google/Chrome/Application/chrome.exe")
    ? "C:/Program Files/Google/Chrome/Application/chrome.exe"
    : undefined);
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 45000,
  globalSetup: "./tests/start-server.ts",
  use: {
    viewport: { width: 1440, height: 900 },
    launchOptions: { executablePath: browser },
  },
});
