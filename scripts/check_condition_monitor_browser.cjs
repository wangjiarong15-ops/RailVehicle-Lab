// Requires the two verified exports made by prepare_onboardeu_measurement.py.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, fixtures, output] = process.argv.slice(2);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({
    executablePath: process.env.RAIL_BROWSER_PATH,
    headless: true,
    args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1080 } });
  try {
    await page.goto(url);
    await require("./workspace_navigation.cjs").reveal(page, "车辆状态监测");
    await page.getByRole("button", { name: /车辆状态监测$/ }).click();
    await page.getByRole("heading", { name: "车辆状态监测", exact: true }).waitFor();
    await page.getByText("直接登记两组公开数据",{exact:true}).click();
    const inputs = page.getByTestId("stFileUploader");
    for (const [i, file] of ["journey_01.csv", "journey_01.json", "journey_00.csv", "journey_00.json"].entries()) {
      await inputs.nth(i).locator("input").setInputFiles(path.join(fixtures, file));
      await inputs.nth(i).getByText(file, { exact: true }).waitFor();
    }
    await page.getByRole("button", { name: "登记两个独立批次" }).click();
    await page.getByRole("button", { name: "运行状态筛查" }).click();
    await page.getByText(/目标 · .*有效 48 窗/).waitFor();
    await page.getByText(/参考 · .*有效 117 窗/).waitFor();
    const [receipt] = await Promise.all([page.waitForEvent("download"),
      page.getByRole("button", { name: "下载检测证据 JSON" }).click()]);
    const evidencePath = path.join(output, "condition-evidence.json");
    await receipt.saveAs(evidencePath);
    const evidence = JSON.parse(await fs.readFile(evidencePath));
    assert.equal(evidence.quality.valid, 48);
    assert.equal(evidence.reference_quality.valid, 117);
    assert.equal(evidence.settings.channels.length, 3);
    const first = evidence.windows.find(row => row.group !== "neither");
    assert.ok(first && first.evidence_id);
    await page.getByText(new RegExp(`原始 CSV 第 ${first.rows[0]} 行`)).waitFor();
    await page.getByRole("slider", { name: "回放样本" }).press("ArrowRight");
    await page.getByText(new RegExp(`原始 CSV 第 ${first.rows[0] + 1} 行`)).waitFor();
    await page.getByText("观察转向架结构", { exact: true }).click();
    const model = page.frameLocator('iframe[title*="bogie_viewer"]').first();
    await model.locator("canvas").first().waitFor();
    await model.locator("canvas").first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, "measured-event-replay.png") });
    const [report] = await Promise.all([page.waitForEvent("download"),
      page.getByRole("button", { name: "下载状态分析 PDF" }).click()]);
    const reportPath = path.join(output, "condition-report.pdf");
    await report.saveAs(reportPath);
    assert.equal((await fs.readFile(reportPath)).subarray(0, 4).toString(), "%PDF");
    await page.getByRole("button", { name: "交给 AI 助手复核" }).click();
    await page.getByRole("heading", { name: "AI 助手", exact: true }).waitFor();
    await page.getByRole("button", { name: "复核数据质量与诊断证据" }).click();
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await page.getByText("车辆状态监测 · 本地诊断工具", { exact: true }).waitFor();
    await page.getByText(new RegExp(`本地复算一致 · CSV 第 ${first.rows[0]}–${first.rows[1]} 行`)).waitFor();
    const comparisonPanel = page.locator(".st-key-cp_condition_run").locator("xpath=ancestor::details[1]");
    await comparisonPanel.locator(":scope > summary").click();
    await page.getByRole("button", { name: "运行六组受控仿真" }).click();
    const exportButton = page.getByRole("button", {name: "下载仿真案例 JSON"});
    await exportButton.waitFor({timeout: 150_000});
    const [simulation] = await Promise.all([page.waitForEvent("download"), exportButton.click()]);
    const simulationPath = path.join(output, "condition-simulation.json");
    await simulation.saveAs(simulationPath);
    const cases = JSON.parse(await fs.readFile(simulationPath));
    const computed = Object.values(cases).filter(row => row.status === "computed");
    assert.equal(Object.keys(cases).length, 6);
    assert.equal(cases.nominal.status, "computed");
    assert.ok(computed.length >= 4);
    assert.equal(new Set(computed.map(row => row.evidence_id)).size, computed.length);
    for (const row of Object.values(cases).filter(row => row.status === "rejected")) {
      assert.ok(row.reason && row.case);
      assert.equal(row.evidence_id, undefined);
    }
    await page.getByText("显示双视窗仿真对比", { exact: true }).click();
    const comparison = page.frameLocator('iframe[title*="bogie_viewer"]').first();
    await comparison.locator("canvas").first().waitFor();
    const cursor = comparison.locator("#sim-time");
    await comparison.locator("#sim-rate").selectOption(".25");
    await comparison.getByRole("button", { name: "播放", exact: true }).click();
    await cursor.evaluate(node => new Promise((resolve, reject) => {
      const expires = performance.now() + 12_000;
      function checkFrame() {
        if (Number(node.value) >= 4) resolve();
        else if (performance.now() > expires) reject(new Error("Solver playback did not advance"));
        else requestAnimationFrame(checkFrame);
      }
      checkFrame();
    }));
    await comparison.getByRole("button", { name: "暂停", exact: true }).click();
    await comparison.getByRole("button", { name: "后一帧", exact: true }).click();
    assert.ok(Number(await cursor.inputValue()) >= 5);
    await comparison.locator("canvas").first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, "simulated-pair.png") });
    assert.equal(await page.getByTestId("stException").count(), 0);
    console.log(`Edge ${browser.version()}: scored separate runs, replayed original rows, exported report and ran six solver cases.`);
  } catch (error) {
    await page.screenshot({ path: path.join(output, "failure.png") }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
