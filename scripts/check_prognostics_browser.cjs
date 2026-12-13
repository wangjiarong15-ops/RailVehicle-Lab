const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, output] = process.argv.slice(2);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.RAIL_BROWSER_PATH, headless: true,
    args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1080 } });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const capture = async (name) => page.screenshot({ path: path.join(output, name + ".png") });
  const download = async (title, dest) => {
    const [file] = await Promise.all([page.waitForEvent("download"), button(title).click()]);
    const target = path.join(output, dest);
    await file.saveAs(target);
    return fs.readFile(target);
  };
  try {
    await page.goto(url);
    await require("./workspace_navigation.cjs").reveal(page, "悬挂健康研究");
    await page.getByTestId("stSidebar").getByRole("button", { name: /悬挂健康研究$/ }).click();
    await button("运行整车对照").click();
    await page.getByText("打开双视窗同步回放", { exact: true }).waitFor({ timeout: 150_000 });
    await page.getByText("打开双视窗同步回放", { exact: true }).click();
    const frame = page.frameLocator('iframe[title*="bogie_viewer"]').first();
    const cursor = frame.locator("#sim-time");
    await frame.locator("#sim-next").click();
    assert.equal(await cursor.inputValue(), "1");
    await frame.locator("canvas").first().scrollIntoViewIfNeeded();
    await capture("paired-vehicle");
    await page.getByText("台架辨识", { exact: true }).click();
    await button("运行辨识与独立复核").click();
    await page.getByText("等效阻尼保留率估计", { exact: true }).waitFor();
    await capture("bench");
    await page.getByText("合成寿命", { exact: true }).click();
    await button("运行合成寿命研究").click();
    await page.locator(".st-key-prognostics_life_chart").waitFor();
    await capture("synthetic-life");
    const result = JSON.parse(await download("下载研究证据 JSON", "suspension-study.json"));
    assert.equal(result.dynamics.length, 2);
    assert.ok(result.dynamics.every(row => row.status === "computed"));
    assert.equal(result.dynamics[1].changes.secondary_left.damping_ns_m.retention, 0.8);
    assert.ok(result.bench.independent_input_rmse_m_s2.noisy < 0.02);
    assert.ok(result.life.scenarios[0].q05_q50_q95_cycles[1] > 0);
    const pdf = await download("下载维护研究 PDF", "suspension-study.pdf");
    assert.equal(pdf.subarray(0, 5).toString(), "%PDF-");
    await button("在 AI 助手中查看研究证据").click();
    await button("导出悬挂研究 PDF").waitFor();
    await page.getByText(result.evidence_id, { exact: true }).waitFor();
    await button("复算合成台架辨识").click();
    await page.getByText("复算证据 " + result.bench.evidence_id, { exact: true }).waitFor();
    assert.equal(await page.getByTestId("stException").count(), 0);
    console.log("Edge " + browser.version() + ": solver pair, bench identification, synthetic forecast and evidence handoff passed.");
  } catch (error) {
    await capture("failure").catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
