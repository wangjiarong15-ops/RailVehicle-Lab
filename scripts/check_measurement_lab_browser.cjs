// Run against a local application with the verified OnboardEU exports.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, fixtures, output] = process.argv.slice(2);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.RAIL_BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1080 } });
    await page.goto(url);
    await require("./workspace_navigation.cjs").reveal(page, "实测数据实验室");
    await page.getByTestId("stSidebar").getByRole("button", { name: /实测数据实验室$/ }).click();
    await page.getByRole("heading", { name: "实测数据实验室" }).waitFor();
    const run = async (journey) => {
      const group = page.locator("details").filter({hasText:"公开数据 · CSV 与来源清单"}).first();
      if (await group.getAttribute("open") === null) await group.locator("summary").first().click();
      const files = group.getByTestId("stFileUploader");
      await files.nth(0).locator("input").setInputFiles(path.join(fixtures, `${journey}.csv`));
      await files.nth(0).getByText(`${journey}.csv`, { exact: true }).waitFor();
      await files.nth(1).locator("input").setInputFiles(path.join(fixtures, `${journey}.json`));
      await files.nth(1).getByText(`${journey}.json`, { exact: true }).waitFor();
      await page.getByRole("button", { name: "校验并登记" }).click();
      await page.getByText(new RegExp(`^已登记 OnboardEU 1.0.0 · ${journey}`)).waitFor();
      await page.getByRole("combobox", { name: "主通道" }).click();
      await page.getByRole("option", { name: "acc_y", exact: true }).click();
      await page.getByRole("button", { name: "计算所选窗口" }).click();
      await page.getByRole("heading", { name: `OnboardEU 1.0.0 · ${journey}` }).waitFor();
      assert.equal(await page.getByTestId("stException").count(), 0);
    };
    await run("journey_00");
    await page.getByText(/98\.5689 Hz/).waitFor();
    await page.getByText(/文件行 2–4831/).waitFor();
    await page.getByRole("tab", { name: "Welch PSD" }).click();
    await page.getByRole("tab", { name: "短时傅里叶" }).click();
    await page.getByTestId("stPlotlyChart").filter({ visible: true }).last().scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, "onboardeu-stft.png") });
    const [download] = await Promise.all([page.waitForEvent("download"),
      page.getByRole("button", { name: "下载带图实验报告" }).click()]);
    await download.saveAs(path.join(output, "onboardeu-browser-report.pdf"));
    assert.equal((await fs.readFile(path.join(output, "onboardeu-browser-report.pdf"))).subarray(0, 4).toString(), "%PDF");
    await page.getByText("31 自由度悬挂敏感性与实测对照", { exact: true }).click();
    await page.getByRole("button", { name: "计算基线与参数扰动" }).click();
    const comparisonChart = page.locator(".st-key-measurement_sensitivity");
    await comparisonChart.waitFor({ timeout: 90_000 });
    await comparisonChart.scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, "onboardeu-sensitivity.png") });
    await page.getByRole("button", { name: "在 AI 助手中核查实验摘要" }).click();
    await page.getByText("实测实验室证据 · 本地核查", { exact: true }).waitFor();
    await page.getByText("OnboardEU 1.0.0 · journey_00 · 实测（清单登记）", { exact: true }).waitFor();
    await page.screenshot({ path: path.join(output, "onboardeu-copilot-evidence.png") });
    await require("./workspace_navigation.cjs").reveal(page, "实测数据实验室");
    await page.getByTestId("stSidebar").getByRole("button", { name: /实测数据实验室$/ }).click();
    await run("journey_03");
    await page.getByText(/频域结果需要至少 64 条/).waitFor();
    assert.equal(await page.getByRole("tab", { name: "短时傅里叶" }).count(), 0);
    console.log(`Edge ${browser.version()}: verified measured import, STFT, PDF, and nonuniform-clock gate.`);
  } finally { await browser.close(); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
