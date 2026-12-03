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
test("shoulder selection changes the projected input and first person uses the eye-level guide", async ({
  page,
  request,
}) => {
  const guide = await request.get("/api/presets/right/guide.png");
  await page.goto("/");
  await page.getByLabel("选择原图", { exact: true }).setInputFiles({
    name: "shoulder-scene.png",
    mimeType: "image/png",
    buffer: await guide.body(),
  });
  const generate = page.getByRole("button", { name: "生成新视角" });
  const result = page.getByRole("img", { name: "生成的新视角" });
  const projectionToggle = page.getByRole("button", { name: "几何底图", exact: true });
  const projection = page.getByRole("img", { name: "几何重投影底图" });
  const maskToggle = page.getByRole("button", { name: "投影缺区", exact: true });

  await expect(page.locator(".pipeline-summary")).toContainText("几何引导 · 整图编辑");
  const preview = page.getByRole("img", { name: "带肩几何机位预览" });
  await page.getByRole("button", { name: "预览带肩机位", exact: true }).click();
  await expect(preview).toBeVisible();
  await expect(preview).toHaveJSProperty("naturalWidth", 640);
  await generate.click();
  await expect(page.getByRole("link", { name: "下载 PNG" })).toBeVisible();
  await expect.poll(() => result.evaluate((element: HTMLImageElement) => element.naturalWidth)).toBe(647);
  const resultSrc = await result.getAttribute("src");
  await projectionToggle.click();
  await expect(projection).toBeVisible();
  const rightSrc = (await projection.getAttribute("src"))!;
  expect(rightSrc).not.toBe(resultSrc);

  await maskToggle.click();
  const mask = page.getByRole("img", { name: "投影缺区蒙版" });
  await expect(mask).toBeVisible();
  const maskSrc = await mask.getAttribute("src");
  expect(maskSrc).not.toBe(rightSrc);
  expect(maskSrc).not.toBe(resultSrc);
  for (const url of [resultSrc, rightSrc, maskSrc]) {
    expect((await request.get(url!)).headers()["content-type"]).toContain("image/png");
  }
  await page.getByRole("button", { name: "结果", exact: true }).click();
  await expect(result).toHaveAttribute("src", resultSrc!);

  await page.getByRole("button", { name: "左肩后方", exact: true }).click();
  await generate.click();
  await expect(projectionToggle).toBeVisible();
  await projectionToggle.click();
  const leftSrc = (await projection.getAttribute("src"))!;
  expect(leftSrc).not.toBe(rightSrc);
  expect((await (await request.get(leftSrc)).body()).equals(await (await request.get(rightSrc)).body())).toBe(false);

  await page.getByRole("button", { name: "第一人称", exact: true }).click();
  await expect(page.locator(".pipeline-summary")).toContainText("机位引导");
  await page.getByRole("button", { name: "本次模型指令" }).click();
  await expect(page.locator(".prompt-body")).toContainText("眼位");
  await generate.click();
  await expect(result).toBeVisible();
  await expect(projectionToggle).toHaveCount(0);
  await expect(page.getByRole("button", { name: "虚拟肩膀", exact: true })).toHaveCount(0);

  await page.getByRole("link", { name: "镜头记录", exact: true }).click();
  const history = page.getByRole("button", { name: /shoulder-scene.png/ });
  await expect(history.filter({ hasText: "几何引导 · 整图编辑" })).toHaveCount(2);
  await expect(history.filter({ hasText: "机位引导" })).toHaveCount(1);

  await history.filter({ hasText: "几何引导 · 整图编辑" }).first().click();
  await page.getByRole("button", { name: "进入评估" }).click();
  await page.getByRole("button", { name: "生成直接提示对照" }).click();
  await expect(page.locator(".lens-frame")).toHaveCount(3);
  await expect(page.getByRole("option", { name: "整图编辑更符合", exact: true })).toHaveAttribute("value", "引导更符合");
});

test("virtual shoulder reopens and downloads the camera-projected foreground for either side", async ({ page }) => {
  const server = await launchTestServer();
  try {
    const request = page.request;
    const generated: Array<{ id: string; result: string; preset: "right" | "left" }> = [];
    for (const preset of ["right", "left"] as const) {
      const guide = await request.get(server.address + "/api/presets/" + preset + "/guide.png");
      const asset = await request.post(server.address + "/api/assets", {
        multipart: {
          file: { name: preset + "-scene.png", mimeType: "image/png", buffer: await guide.body() },
        },
      });
      expect(asset.ok()).toBe(true);
      const { id } = await asset.json();
      const record = await request.post(server.address + "/api/shots", { data: { source: id, preset } });
      expect(record.ok()).toBe(true);
      const shot = (await record.json()).id;
      const endpoint = server.address + "/api/shots/" + shot;
      expect((await request.post(endpoint + "/generate")).status()).toBe(202);
      await expect.poll(async () => (await (await request.get(endpoint)).json()).state,
        { timeout: 15000 }).toBe("succeeded");
      generated.push(await (await request.get(endpoint)).json());
    }
    await page.setViewportSize({ width: 360, height: 820 });
    await page.goto(server.address);
    for (const shot of generated) {
      await page.getByRole("link", { name: "镜头记录", exact: true }).click();
      await page.getByRole("button", { name: new RegExp(shot.preset + "-scene\\.png") }).click();
      const cleanUrl = "/api/assets/" + shot.result;
      const shoulderUrl = "/api/shots/" + shot.id + "/shoulder.png";
      const plain = page.getByRole("img", { name: "生成的新视角" });
      await expect(plain).toHaveAttribute("src", cleanUrl);
      const variant = page.getByRole("button", { name: "虚拟肩膀", exact: true });
      await variant.click();
      await expect(variant).toHaveAttribute("aria-pressed", "true");
      const image = page.getByRole("img", { name: "含虚拟肩膀的生成结果" });
      await expect(image).toHaveAttribute("src", shoulderUrl);
      await expect.poll(() => image.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
      await expect(page.locator(".stage-tools")).toContainText(shot.preset === "right" ? "左下入镜" : "右下入镜");
      const download = page.waitForEvent("download");
      await page.getByRole("link", { name: "下载加肩版 PNG", exact: true }).click();
      expect((await download).suggestedFilename()).toMatch(/\.png$/);
      await variant.click();
      await expect(plain).toHaveAttribute("src", cleanUrl);
      await expect(page.getByRole("link", { name: "下载 PNG", exact: true })).toHaveAttribute("href", cleanUrl + "?download=true");
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    await server.stop();
  }
});

test("Wanx selection supports shoulder geometry and explains modes requiring another model", async ({ page }) => {
  const server = await launchTestServer(true);
  try {
    await page.goto(server.address);
    await page.getByRole("button", { name: "模型待配置", exact: true }).click();
    const panel = page.getByRole("dialog", { name: "模型设置" });
    await panel.getByLabel("服务商").selectOption("wanx");
    await expect(panel.getByLabel("图像模型")).toHaveValue("wan2.7-image");
    await panel.getByLabel("图像模型").selectOption("wanx2.1-imageedit");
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
    await expect(page.locator(".pipeline-summary")).toContainText("万相 2.1 使用蒙版补图");
    const drafted = page.waitForResponse((response) =>
      response.url().endsWith("/api/shots") && response.request().method() === "POST"
    );
    await page.getByRole("button", { name: "保存镜头方案", exact: true }).click();
    expect((await (await drafted).json()).pipeline).toBe("geometry");
    await page.getByRole("button", { name: "模型已配置", exact: true }).click();
    await panel.getByLabel("图像模型").selectOption("wan2.7-image");
    await panel.locator("input[type=password]").fill("fixture-wan27-key");
    await panel.getByRole("button", { name: "应用配置" }).click();
    await expect(page.locator(".pipeline-summary")).toContainText("几何引导 · 整图编辑");
    const switched = page.waitForResponse((response) =>
      response.url().endsWith("/api/shots") && response.request().method() === "POST"
    );
    await page.getByRole("button", { name: "保存镜头方案", exact: true }).click();
    expect((await (await switched).json()).pipeline).toBe("whole_frame");
    await page.getByRole("button", { name: "第一人称", exact: true }).click();
    await expect(generate).toBeEnabled();

    await page.getByRole("button", { name: "模型已配置", exact: true }).click();
    await panel.getByLabel("图像模型").selectOption("wanx2.1-imageedit");
    await panel.locator("input[type=password]").fill("fixture-wanx-key");
    await panel.getByRole("button", { name: "应用配置" }).click();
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
