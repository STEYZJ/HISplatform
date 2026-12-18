import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../..");
const outDir = join(root, "var", "ui-smoke");
mkdirSync(outDir, { recursive: true });

const base = process.env.HISPLATFORM_URL || "http://127.0.0.1:8010";
const browser = await chromium.launch({ headless: true });
const report = {
  base,
  pages: [],
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  layout: {},
  leakedEnglish: [],
};

const VISIBLE_ENGLISH = ["Quick Search", "Support", "Settings", "Model Zoo", "Experiments", "Overview", "Compare"];

const smokeUser = process.env.HISPLATFORM_SMOKE_USER;
const smokePassword = process.env.HISPLATFORM_SMOKE_PASSWORD;
let storageState;
if (smokePassword) {
  const loginContext = await browser.newContext();
  const loginPage = await loginContext.newPage();
  await loginPage.goto(base, { waitUntil: "domcontentloaded" });
  await loginPage.waitForTimeout(900);
  if (await loginPage.getByRole("button", { name: "登录", exact: true }).count()) {
    await loginPage.getByLabel("用户名").fill(smokeUser || "admin");
    await loginPage.getByLabel("密码").fill(smokePassword);
    await loginPage.getByRole("button", { name: "登录", exact: true }).click();
    await loginPage.waitForTimeout(1200);
  } else if (await loginPage.getByText("创建管理员").count()) {
    throw new Error("HISPLATFORM_SMOKE_PASSWORD is set but the platform still needs setup");
  }
  storageState = await loginContext.storageState();
  await loginContext.close();
}

async function openPage(path, screenshotName, viewport = { width: 1440, height: 1000 }) {
  const context = await browser.newContext({ viewport, storageState });
  const page = await context.newPage();
  page.on("console", (message) => {
    if (message.type() === "error") report.consoleErrors.push(`${path}: ${message.text()}`);
  });
  page.on("pageerror", (error) => report.pageErrors.push(`${path}: ${error.message}`));
  page.on("requestfailed", (request) => report.failedRequests.push(`${path}: ${request.url()} ${request.failure()?.errorText}`));
  const response = await page.goto(`${base}${path}`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1200);
  const title = await page.title();
  const h1 = await page.locator("h1").first().textContent().catch(() => null);
  const bodyText = await page.locator("body").innerText().catch(() => "");
  for (const word of VISIBLE_ENGLISH) {
    if (bodyText.includes(word)) report.leakedEnglish.push(`${path}: ${word}`);
  }
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  await page.screenshot({ path: join(outDir, `${screenshotName}.png`), fullPage: true });
  report.pages.push({ path, status: response?.status(), title, h1: h1?.trim(), overflow });
  return { page, context };
}

for (const [path, name] of [
  ["/", "dashboard"],
  ["/datasets", "datasets"],
  ["/models", "models"],
  ["/model-assets", "model-assets"],
  ["/runs", "runs"],
  ["/benchmark", "benchmark"],
  ["/compare", "compare"],
  ["/settings", "settings"],
  ["/agent", "agent"],
  ["/runs/new", "new-run"],
]) {
  const { context } = await openPage(path, name);
  await context.close();
}

// Model detail (first model card)
{
  const { page, context } = await openPage("/models", "models-before-detail");
  const firstModel = page.locator('a[href^="/models/"]').first();
  if (await firstModel.count()) {
    await firstModel.click();
    await page.waitForTimeout(900);
    const heading = await page.locator("h1").first().textContent().catch(() => "");
    await page.screenshot({ path: join(outDir, "model-detail.png"), fullPage: true });
    report.pages.push({ path: "/models/:id", h1: heading?.trim() });
  }
  await context.close();
}

// Comparison result (when at least two completed runs exist)
{
  const payload = await fetch(`${base}/api/runs?status=completed&limit=20`).then((response) => response.json()).catch(() => ({ items: [] }));
  const ids = (payload.items || []).slice(0, 2).map((item) => item.id);
  if (ids.length >= 2) {
    const { context } = await openPage(`/compare?runs=${ids.join(",")}`, "compare-results");
    report.pages.push({ path: "/compare?runs=…", runIds: ids });
    await context.close();
  }
}

// Run detail (only when at least one run exists)
{
  const { page, context } = await openPage("/runs", "runs-with-data");
  const firstRun = page.locator('a[href^="/runs/"]').first();
  if (await firstRun.count()) {
    await firstRun.click();
    await page.waitForTimeout(1500);
    const heading = await page.locator("h1").first().textContent().catch(() => "");
    const mapImages = await page.locator("img").count();
    await page.screenshot({ path: join(outDir, "run-detail.png"), fullPage: true });
    report.pages.push({ path: "/runs/:id", h1: heading?.trim(), images: mapImages });
  }
  await context.close();
}

// Dataset detail and preview
{
  const { page, context } = await openPage("/datasets", "datasets-before-detail");
  const firstCard = page.locator('a[href^="/datasets/"]').first();
  if (await firstCard.count()) {
    await firstCard.click();
    await page.waitForTimeout(900);
    const heading = await page.locator("h1").first().textContent().catch(() => "");
    const image = page.locator("img").first();
    const loaded = await image.evaluate((node) => node.complete && node.naturalWidth > 0).catch(() => false);
    await page.screenshot({ path: join(outDir, "dataset-detail.png"), fullPage: true });
    report.pages.push({ path: "/datasets/:id", h1: heading?.trim(), previewLoaded: loaded });
  }
  await context.close();
}

// Model import modal
{
  const { page, context } = await openPage("/models", "models-before-import");
  await page.getByRole("button", { name: /导入模型包/ }).click();
  await page.waitForTimeout(300);
  const modalVisible = await page.getByText("导入模型包").first().isVisible();
  await page.screenshot({ path: join(outDir, "model-import-modal.png"), fullPage: false });
  report.pages.push({ path: "/models#import", modalVisible });
  await page.keyboard.press("Escape");
  await context.close();
}

// Mobile layout and navigation
{
  const { page, context } = await openPage("/", "dashboard-mobile", { width: 390, height: 844 });
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  report.layout.mobile = overflow;
  await page.getByRole("button", { name: "打开导航" }).click();
  await page.waitForTimeout(250);
  report.layout.mobileNav = await page.locator("aside").last().getByText("模型资产").first().isVisible();
  await page.screenshot({ path: join(outDir, "dashboard-mobile-nav.png"), fullPage: false });
  await context.close();
}

// Centering of the content shell
{
  const { page, context } = await openPage("/", "dashboard-centering");
  report.layout.fontsLoaded = await page.evaluate(() => ({
    inter: document.fonts.check('16px Inter'),
    jetbrainsMono: document.fonts.check('16px "JetBrains Mono"'),
  }));
  report.layout.centering = await page.evaluate(() => {
    const main = document.querySelector("main");
    if (!main) return null;
    const rect = main.getBoundingClientRect();
    return {
      mainLeft: rect.left,
      mainRight: rect.right,
      mainWidth: rect.width,
      viewport: window.innerWidth,
      centerDelta: Math.abs(rect.left + rect.width / 2 - window.innerWidth / 2),
    };
  });
  await context.close();
}

await browser.close();
writeFileSync(join(outDir, "report.json"), JSON.stringify(report, null, 2));
console.log(JSON.stringify(report, null, 2));
