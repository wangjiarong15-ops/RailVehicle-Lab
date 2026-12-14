const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, output] = process.argv.slice(2);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  await fs.mkdir(output, {recursive: true});
  const browser = await chromium.launch({executablePath: process.env.RAIL_BROWSER_PATH, headless: true,
    args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]});
  const page = await browser.newPage({viewport: {width: 1440, height: 1080}});
  const button = name => page.getByRole("button", {name, exact: true});
  const capture = name => page.screenshot({path: path.join(output, name + ".png")});
  async function download(title, name) {
    const [artifact] = await Promise.all([page.waitForEvent("download"), button(title).click()]);
    const target = path.join(output, name);
    await artifact.saveAs(target);
    return fs.readFile(target);
  }
  try {
    await page.goto(url);
    await require("./workspace_navigation.cjs").reveal(page, "车辆—轨道故障诊断");
    await page.getByTestId("stSidebar").getByRole("button", {name: /车辆—轨道故障诊断$/}).click();
    await button("批准并运行溯源试验").click();
    await page.getByRole("heading", {name: "候选解释"}).waitFor({timeout: 150_000});
    await page.getByText("时频", {exact: true}).click();
    await page.locator(".st-key-xiv_features .heatmaplayer").first().waitFor();
    await page.locator('.st-key-xiv_features:not([data-stale="true"])').scrollIntoViewIfNeeded();
    await capture("features");
    await page.getByText("显示名义与注入双视窗", {exact: true}).click();
    const frame = page.frameLocator('iframe[title*="bogie_viewer"]').first();
    await frame.locator("#sim-next").click();
    assert.equal(await frame.locator("#sim-time").inputValue(), "1");
    await frame.locator("#sim-time").evaluate(node => {
      node.value = "72";
      node.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await frame.getByText(/0\.720 s/).first().waitFor();
    await frame.locator("canvas").first().scrollIntoViewIfNeeded();
    await capture("paired-track");
    const evidence = JSON.parse(await download("下载溯源 JSON", "fault-diagnostics.json"));
    assert.equal(evidence.scenario[0].kind, "vertical_bump");
    assert.equal(evidence.candidates.length, 4);
    assert.equal((await download("下载诊断 PDF", "fault-diagnostics.pdf")).subarray(0, 5).toString(), "%PDF-");
    await button("在 AI 助手中复核溯源证据").click();
    await button("导出已绑定诊断 PDF").waitFor();
    await page.getByText(evidence.evidence_id, {exact: false}).first().waitFor();
    await button("返回诊断并审批新试验").click();
    await page.getByText("轨道反演", {exact: true}).click();
    await button("批准并运行合成轨道反演").click();
    await button("下载反演证据 JSON").waitFor({timeout: 150_000});
    const inverse = JSON.parse(await download("下载反演证据 JSON", "track-inversion.json"));
    assert.ok(inverse.controls[0].profile_rmse_mm < 0.01);
    assert.ok(inverse.controls[2].profile_rmse_mm > inverse.controls[0].profile_rmse_mm);
    await page.locator(".st-key-xiv_inverse_chart").scrollIntoViewIfNeeded();
    await capture("inverse");
    assert.equal(await page.getByTestId("stException").count(), 0);
    console.log("Edge " + browser.version() + ": fault injection, signals, three-dimensional playback, PDF and inverse passed.");
  } catch (error) {
    await capture("failure").catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
