// Run against a local instance seeded with two fictional batches, with AI disabled.
// node scripts/check_frontend_product_browser.cjs http://127.0.0.1:8572 output-directory
const assert = require("node:assert/strict");
const { mkdir, readFile } = require("node:fs/promises");
const { resolve } = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

const address = new URL(process.argv[2]);
assert.equal(address.origin, `http://127.0.0.1:${address.port}`);
address.searchParams.set("embed_options", "dark_theme");
const output = resolve(process.argv[3]);
const reviewTitle = "阈值超限复核";
const heading = (page, name) => page.getByRole("heading", {
  name, exact: true, level: name === reviewTitle ? 1 : undefined,
});
const sidebar = (page) => page.getByTestId("stSidebar");
const button = (page, key) => page.locator(`[class~="st-key-${key}"] button:visible`);
const nav = (page, name) => sidebar(page).getByRole("button", { name: new RegExp(`${name}$`) });

async function audit(browser, width, height) {
  const page = await browser.newPage({ viewport: { width, height }, acceptDownloads: true });
  page.setDefaultTimeout(20000);
  await page.route("**/*", (route) => new URL(route.request().url()).origin === address.origin ||
    /^(blob:|data:)/.test(route.request().url()) ? route.continue() : route.abort());
  const errors = [];
  const captures = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const main = page.getByTestId("stMain");
  async function waitForRender() {
    await page.getByRole("button", { name: "Stop", exact: true }).waitFor({ state: "hidden" });
    await main.locator('[data-stale="true"]').first().waitFor({ state: "detached" });
  }
  async function save(name, resetScroll = true) {
    await waitForRender();
    assert.equal(await page.getByTestId("stException").count(), 0, name);
    assert(await main.evaluate((node) => node.scrollWidth <= node.clientWidth + 1), `${name}: horizontal overflow`);
    if (resetScroll) await main.evaluate((node) => node.scrollTo(0, 0));
    await page.screenshot({ path: resolve(output, `${width}-${name}.png`), animations: "disabled" });
    captures.push(name);
  }
  async function open(label, title) {
    await require("./workspace_navigation.cjs").reveal(page, label);
    await nav(page, label).click();
    await heading(page, title).waitFor();
    await nav(page, label).and(page.getByTestId("stBaseButton-primary")).waitFor();
  }
  const expectThreshold = () => page.waitForFunction(
    () => Number(document.querySelector(".st-key-analysis_threshold input")?.value) === 1.1);
  try {
    await page.goto(address.href);
    await heading(page, "工程工作台").waitFor();
    for (const label of ["工作台首页", "车辆管理", "数据导入", "运行分析", reviewTitle, "批次对比", "AI 证据解读", "三维转向架", "分析报告"]) {
      await require("./workspace_navigation.cjs").reveal(page, label);
      await nav(page, label).waitFor();
    }
    await page.getByText("DEMO-001", { exact: false }).first().waitFor();
    await page.getByTestId("stMetricValue").first().waitFor();
    await page.getByTestId("stPlotlyChart").first().locator(".main-svg").first().waitFor();
    await save("01-home");

    await open("车辆管理", "车辆参数");
    await button(page, "vehicle_edit_open").waitFor();
    await save("02-vehicles");
    await open("数据导入", "CSV 数据导入");
    await page.getByTestId("stFileUploader").waitFor();
    await save("03-data");
    await open("运行分析", "运行分析");
    await page.getByTestId("stPlotlyChart").first().waitFor();
    const threshold = page.locator(".st-key-analysis_threshold input");
    await threshold.fill("1.1");
    await threshold.press("Enter");
    await expectThreshold();
    await save("04-analysis");
    await open(reviewTitle, reviewTitle);
    await page.locator(".st-key-anomaly_review_event").waitFor();
    await expectThreshold();
    await save("05-anomalies");
    await button(page, "run_analysis_bogie_jump").click();
    await heading(page, "三维诊断工作台").waitFor();
    await page.getByText("已定位到所选统计证据的异常样本。", { exact: true }).waitFor();
    const frame = page.frameLocator("iframe[title*=bogie_viewer]").first();
    const viewer = frame.locator('#workbench[data-status="ready"][data-model="glb"][data-components="54"]');
    await viewer.waitFor({ timeout: 30000 });
    const canvas = frame.locator("canvas");
    const box = await canvas.boundingBox();
    assert(box && box.width >= 420 && box.height >= 320, "GLB canvas too small");
    const readings = page.locator(".st-key-bogie_status_card");
    await readings.getByRole("heading", { name: "观测读数", exact: true }).waitFor();
    await readings.getByText(/09:30:30.*第 31\/120 条/).waitFor();
    const readingsBox = await readings.boundingBox();
    assert(readingsBox && readingsBox.width >= 175, "Not enough space for observation readings");
    await save("06-bogie");
    await viewer.scrollIntoViewIfNeeded();
    await save("07-bogie-detail", false);
    await button(page, "bogie_play").click();
    await page.waitForFunction(() => document.querySelector(".st-key-bogie_pause button")?.disabled === false);
    await button(page, "bogie_pause").click();
    await page.waitForFunction(() => [...document.querySelectorAll(".st-key-bogie_pause button")]
      .some((node) => node.getBoundingClientRect().width > 0 && node.disabled));
    await button(page, "bogie_reset").click();
    await button(page, "bogie_return_analysis").click();
    await heading(page, reviewTitle).waitFor();
    await expectThreshold();

    await open("AI 证据解读", "AI 分析中心");
    await page.getByText("核查证据", { exact: true }).waitFor();
    assert(await button(page, "ai_center_generate").isDisabled(), "AI must be disabled on the fixture server");
    await save("08-ai");
    await page.getByRole("button", { name: "返回分析页面", exact: true }).click();
    await heading(page, reviewTitle).waitFor();
    const timeRange = page.locator(".st-key-threshold-review-time");
    await timeRange.getByText(/2026-10-09 17:30:00 UTC\+8/).waitFor();
    await timeRange.getByRole("radio", {name:"UTC", exact:true}).click({force:true});
    await timeRange.getByText(/2026-10-09 09:30:00 UTC /).waitFor();
    const adjustTime = page.getByText("调整筛选（UTC）", { exact: true });
    await adjustTime.click();
    const seconds = page.locator('[class*="st-key-analysis_end_time_"]')
      .getByRole("spinbutton", { name: /second|秒/i });
    await seconds.press("1");
    await seconds.press("5");
    await seconds.press("Tab");
    await page.getByText("分析样本数：76 行", { exact:true }).waitFor();
    await waitForRender();
    await adjustTime.click();
    const eventWidget = page.locator(".st-key-anomaly_review_event");
    await eventWidget.evaluate((node) => node.scrollIntoView({ block: "center" }));
    const verticalOption = page.getByRole("option", { name: /2\.\s*垂向/ });
    // React may replace the list between visibility and click after a Streamlit rerun.
    for (let attempt = 0; attempt < 3; attempt++) {
      await waitForRender();
      if (!await verticalOption.isVisible())
        await eventWidget.getByRole("button", { name: "Open", exact: true }).click();
      try {
        await verticalOption.click({ timeout: 3000 });
        break;
      } catch (error) {
        if (attempt === 2) throw error;
      }
    }
    const reviewRow = page.getByRole("row").filter({ hasText:"垂向超阈区段" });
    await reviewRow.getByText("2026-10-09 09:31:10 UTC", { exact: true }).waitFor();
    await waitForRender();
    await open("联动分析", "联动分析");
    await readings.getByText(/第 71\/120 条/).waitFor();
    await viewer.waitFor();
    await button(page, "bogie_return_analysis").click();
    await heading(page, reviewTitle).waitFor();
    await expectThreshold();
    await button(page, "ai_center_link_single").click();
    await heading(page, "AI 分析中心").waitFor();
    const verticalEvidence = page.getByText("证据 ID · event.vertical.001", { exact:true });
    await verticalEvidence.waitFor();
    await save("08b-ai-selected");
    await button(page, "ai_center_evidence_jump").click();
    await heading(page, "三维诊断工作台").waitFor();
    await readings.getByText(/09:31:10.*第 71\/120 条/).waitFor();
    await page.getByText(/循环窗口：所选分析范围.*0–75 秒/).waitFor();
    await viewer.waitFor({ timeout: 30000 });
    await save("07b-bounded-replay");
    await button(page, "bogie_return_evidence").click();
    await heading(page, "AI 分析中心").waitFor();
    await verticalEvidence.waitFor();
    await waitForRender();
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await button(page, "ai_center_original_report").click();
    await heading(page, "分析报告").waitFor();
    await expectThreshold();
    await page.getByText("76 行观测 · 2 段超阈区段", { exact: true }).waitFor();
    await page.getByText("超阈规则：加速度绝对值大于 1.1 m/s²。", { exact: true }).waitFor();
    await button(page, "generate_analysis_report").click();
    const [pdf] = await Promise.all([page.waitForEvent("download"),
      page.getByRole("button", { name: "下载 PDF 报告", exact: true }).click()]);
    assert.equal((await readFile(await pdf.path())).subarray(0, 4).toString(), "%PDF");
    await save("09-report");
    await open("批次对比", "批次对比");
    await page.locator(".st-key-comparison_vehicle_id").waitFor();
    await save("10-comparison");
    await open("运行分析", "运行分析");
    await expectThreshold();
    // A Streamlit update can remove aria-expanded from the sidebar container.
    // Check the sidebar's actual viewport geometry after its transition settles.
    const sidebarInViewport = (expanded) => page.waitForFunction((shouldBeOpen) => {
      const node = document.querySelector('[data-testid="stSidebar"]');
      if (!node) return !shouldBeOpen;
      const { left, right, width, height } = node.getBoundingClientRect();
      const visibleWidth = getComputedStyle(node).visibility === "hidden"
        ? 0 : Math.max(0, Math.min(right, window.innerWidth) - Math.max(left, 0));
      return shouldBeOpen ? width > 100 && height > 0 && visibleWidth >= width - 1
        : visibleWidth <= 1 || height === 0;
    }, expanded);
    await page.getByTestId("stSidebarCollapseButton").locator("button").click();
    const expand = page.getByTestId("stExpandSidebarButton");
    await expand.waitFor();
    await sidebarInViewport(false);
    await expand.click();
    await expand.waitFor({ state: "hidden" });
    await sidebarInViewport(true);
    await nav(page, "运行分析").and(page.getByTestId("stBaseButton-primary")).waitFor();
    await expectThreshold();
    const light = new URL(address);
    light.searchParams.set("embed_options", "light_theme");
    light.searchParams.set("rail_page", "运行分析");
    await page.goto(light.href);
    await heading(page, "运行分析").waitFor();
    await page.getByTestId("stPlotlyChart").first().locator(".main-svg").first().waitFor();
    await save("11-analysis-light");
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ width, height, screenshots: captures.length, glbParts: 54, pdf: true }));
  } catch (error) {
    await page.screenshot({ path: resolve(output, `${width}-failure.png`) });
    throw error;
  } finally {
    await page.close();
  }
}

async function main() {
  await mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.RAIL_BROWSER_PATH, headless: true,
    args: process.env.RAIL_SOFTWARE_WEBGL ? ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] : [] });
  try {
    const results = await Promise.allSettled([audit(browser, 1366, 768), audit(browser, 1920, 1080)]);
    for (const result of results) if (result.status === "rejected") console.error(result.reason);
    if (results.some(({ status }) => status === "rejected")) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
