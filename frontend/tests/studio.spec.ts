import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { launchTestServer } from "./start-server";
test.use({ baseURL: async ({}, use) => use(process.env.POV_E2E_BASE!) });

test("model settings fit a short viewport and apply a session key to the local server", async ({ page }) => {
  const server = await launchTestServer(true);
  try {
    await page.setViewportSize({ width: 320, height: 320 });
    await page.goto(server.address);
    const status = page.getByRole("button", { name: "模型待配置", exact: true });
    await status.click();
    const panel = page.getByRole("dialog", { name: "模型设置" });
    const form = panel.locator("form");
    await expect(panel.getByLabel("图像模型")).toBeVisible();
    const bounds = (await panel.boundingBox())!;
    expect(bounds.y).toBeGreaterThanOrEqual(0);
    expect(bounds.y + bounds.height).toBeLessThanOrEqual(320);
    expect(await form.evaluate((f) => f.scrollHeight > f.clientHeight && f.scrollWidth === f.clientWidth)).toBe(true);
    await form.hover();
    await page.mouse.wheel(0, 500);
    await expect.poll(() => form.evaluate((f) => f.scrollTop)).toBeGreaterThan(0);
    await page.keyboard.press("Escape");
    await expect(panel).toHaveCount(0);
    await expect(status).toBeFocused();

    await page.getByRole("button", { name: "配置模型", exact: true }).click();
    await expect(panel.getByRole("button", { name: "应用配置" })).toBeDisabled();
    const provider = panel.getByLabel("服务商");
    await panel.getByLabel("百炼 API Key（北京）", { exact: true }).fill("qwen-fixture");
    await provider.selectOption("openai");
    await expect(panel.getByLabel("图像模型")).toHaveValue("gpt-image-2");
    await expect(panel.getByLabel("OpenAI API Key", { exact: true })).toHaveValue("");
    await provider.selectOption("gemini");
    await panel.getByLabel("图像模型").selectOption("gemini-3-pro-image");
    const key = panel.getByLabel("Gemini API Key", { exact: true });
    await expect(key).toHaveAttribute("type", "password");
    await key.fill("fixture invalid");
    await panel.getByRole("button", { name: "应用配置" }).click();
    await expect(panel.getByRole("alert")).toContainText("空格");
    await key.fill("fixture-browser-only");
    await panel.getByRole("button", { name: "应用配置" }).click();
    await expect(panel).toHaveCount(0);
    await page.reload();
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.getByRole("button", { name: "模型已配置", exact: true }).click();
    await expect(panel).toContainText("当前已启用 gemini-3-pro-image");
    await expect(key).toHaveValue("");
    await panel.getByRole("button", { name: "清除本次密钥" }).click();
    await expect(status).toBeVisible();
  } finally {
    await server.stop();
  }
});

test("upload, custom references, navigation during generation, review and persisted decision", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const bytes = await (
    await request.get("/api/presets/right/guide.png")
  ).body();
  const upload = {
    name: "integration-scene.png",
    mimeType: "image/png",
    buffer: bytes,
  };
  await page.goto("/");
  await page.getByLabel("选择原图", { exact: true }).setInputFiles(upload);
  await page.getByRole("button", { name: "自定义机位图", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "保存镜头方案" }),
  ).toBeDisabled();
  await page
    .getByLabel("选择机位图", { exact: true })
    .setInputFiles({ ...upload, name: "my-board.png" });
  await page.getByLabel("补充说明").fill("保留近处水杯和远处窗户");
  await page.getByRole("button", { name: "本次模型指令" }).click();
  await expect(page.locator(".prompt-body")).toContainText("保留近处水杯");
  await expect(page.locator(".prompt-body")).toContainText("自定义机位图");
  await page.getByRole("button", { name: "生成新视角" }).click();
  for (let i = 0; i < 8; i++) {
    await page.getByRole("link", { name: "效果评估", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: "效果评估", exact: true }),
    ).toBeVisible();
    await page.getByRole("link", { name: "镜头工作台", exact: true }).click();
  }
  await expect(page.getByRole("link", { name: "下载 PNG" })).toBeVisible();
  await page.getByRole("button", { name: "进入评估" }).click();
  await page.getByRole("button", { name: "生成直接提示对照" }).click();
  await expect(page.locator(".lens-frame")).toHaveCount(3);
  await page.locator(".lens-frame").first().click();
  await page.getByLabel("同步放大").selectOption("2");
  await page.getByLabel("观察结论").selectOption("引导更符合");
  await page.getByLabel("判断依据").fill("远近位置关系清楚");
  await page.getByRole("button", { name: "保存评估", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("已保存");
  await page.reload();
  await expect(page.getByLabel("判断依据")).toHaveValue("远近位置关系清楚");
  const dl = page.waitForEvent("download");
  await page.getByRole("button", { name: "导出 JSON" }).click();
  const path = await (await dl).path();
  expect(
    JSON.parse(readFileSync(path!, "utf-8")).points.source.near,
  ).toHaveLength(2);
  expect(errors).toEqual([]);
});
test("shoulder conversion exposes the reprojection and mask separately from the model result", async ({
  page,
  request,
}) => {
  const bytes = await (await request.get("/api/presets/right/guide.png")).body();
  await page.goto("/");
  await page.getByLabel("选择原图", { exact: true }).setInputFiles({
    name: "geometry-scene.png",
    mimeType: "image/png",
    buffer: bytes,
  });
  await expect(page.locator(".pipeline-summary")).toContainText("几何重投影 + 补图");
  await page.getByRole("button", { name: "生成新视角" }).click();
  await expect(page.getByRole("link", { name: "下载 PNG" })).toBeVisible();
  const result = page.getByRole("img", { name: "生成的新视角" });
  const resultSrc = await result.getAttribute("src");
  await page.getByRole("button", { name: "几何底图", exact: true }).click();
  const projected = page.getByRole("img", { name: "几何重投影底图" });
  await expect(projected).toBeVisible();
  const projectedSrc = await projected.getAttribute("src");
  expect(projectedSrc).not.toBe(resultSrc);
  await page.getByRole("button", { name: "待补蒙版", exact: true }).click();
  const mask = page.getByRole("img", { name: "待补区域蒙版" });
  await expect(mask).toBeVisible();
  const maskSrc = await mask.getAttribute("src");
  expect(maskSrc).not.toBe(projectedSrc);
  expect(maskSrc).not.toBe(resultSrc);
  for (const url of [resultSrc, projectedSrc, maskSrc]) {
    expect((await request.get(url!)).headers()["content-type"]).toContain("image/png");
  }
  await page.getByRole("button", { name: "结果", exact: true }).click();
  await expect(result).toHaveAttribute("src", resultSrc!);
  await page.getByRole("link", { name: "镜头记录", exact: true }).click();
  await expect(page.getByRole("button", { name: /geometry-scene.png/ })).toContainText("几何重投影 + 补图");
});

test("Wanx selection supports shoulder geometry and explains modes requiring another model", async ({ page }) => {
  const server = await launchTestServer(true);
  try {
    await page.goto(server.address);
    await page.getByRole("button", { name: "模型待配置", exact: true }).click();
    const panel = page.getByRole("dialog", { name: "模型设置" });
    await panel.getByLabel("服务商").selectOption("wanx");
    await expect(panel).toContainText("蒙版补图");
    await panel.locator("input[type=password]").fill("fixture-wanx-key");
    await panel.getByRole("button", { name: "应用配置" }).click();
    await expect(panel).toHaveCount(0);

    const guide = await page.request.get(server.address + "/api/presets/right/guide.png");
    const bytes = await guide.body();
    await page.getByLabel("选择原图", { exact: true }).setInputFiles({
      name: "wanx-scene.png",
      mimeType: "image/png",
      buffer: bytes,
    });
    const generate = page.getByRole("button", { name: "生成新视角" });
    await expect(generate).toBeEnabled();
    await page.getByRole("button", { name: "第一人称", exact: true }).click();
    await expect(generate).toBeDisabled();
    await expect(page.getByRole("button", { name: "更换模型", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "保存镜头方案", exact: true })).toBeEnabled();
    await page.getByRole("button", { name: "自定义机位图", exact: true }).click();
    await page.getByLabel("选择机位图", { exact: true }).setInputFiles({
      name: "wanx-reference.png",
      mimeType: "image/png",
      buffer: bytes,
    });
    await expect(generate).toBeDisabled();
    await expect(page.getByRole("button", { name: "保存镜头方案", exact: true })).toBeEnabled();
  } finally {
    await server.stop();
  }
});

test("mobile preset-only draft is editable and fits screen", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const bytes = await (await request.get("/api/presets/left/guide.png")).body();
  await page
    .getByLabel("选择原图", { exact: true })
    .setInputFiles({
      name: "portrait.png",
      mimeType: "image/png",
      buffer: bytes,
    });
  await page.getByRole("button", { name: "左肩后方", exact: true }).click();
  await page.getByRole("button", { name: "保存镜头方案" }).click();
  await page.getByRole("link", { name: "镜头记录", exact: true }).click();
  await page
    .getByRole("button", { name: /portrait.png/ })
    .first()
    .click();
  await expect(
    page.getByRole("button", { name: "左肩后方", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});
