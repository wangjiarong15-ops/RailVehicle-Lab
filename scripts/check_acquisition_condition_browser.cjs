const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, output, relay] = process.argv.slice(2);
  const twin = new URL(url);
  assert.equal(twin.hostname, "127.0.0.1");
  twin.searchParams.set("rail_page", "数字孪生工作台");
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.RAIL_BROWSER_PATH, headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const evidence = async () => {
    const exportButton=button("下载采集筛查证据 JSON");
    await exportButton.waitFor();
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await page.locator('[data-stale="true"]').first().waitFor({state:"detached"});
    await exportButton.scrollIntoViewIfNeeded();
    const [download] = await Promise.all([page.waitForEvent("download"), exportButton.click()]);
    return JSON.parse(await fs.readFile(await download.path()));
  };
  try {
    await page.goto(twin.href);
    await page.getByTestId("stRadio").getByText("在线采集与状态估计", { exact: true }).click();
    await button("建立本地模拟采集").click();
    await button("启用采集窗口筛查").click();
    await page.getByText("等待第一个完整窗口。缺测窗口会单独记录。", { exact: true }).waitFor();
    await button("连接或恢复").click();
    await page.getByText(/接收中 · 虚构模拟采集/).waitFor();
    await page.getByText(/有效 [1-9][0-9]* 窗 · 排除/).waitFor();
    await button("模拟断线").click();
    await page.getByText(/当前记录回放 · 虚构模拟采集/).waitFor();
    const paused = await evidence();
    assert.ok(paused.quality.valid < 10);
    await button("连接或恢复").click();
    await page.getByText("已结束", { exact: true }).waitFor({ timeout: 45_000 });
    await page.getByText("有效 10 窗 · 排除 2 窗 · 当前证据覆盖已接收 953 包", { exact: true }).waitFor();
    const complete = await evidence();
    assert.equal(complete.source, "simulated");
    assert.equal(complete.target_packet_count, 953);
    assert.equal(complete.coordinate, "zero_based_common_trigger_tick");
    assert.deepEqual(complete.windows[1].rows, [25, 49]);
    assert.equal(complete.windows[1].packet_offsets.length, 24);
    await page.getByText("持久化采集与恢复", { exact: true }).click();
    await button("将当前原始记录保存为新档案").click();
    await page.getByText("原始包已写入独立采集档案。", { exact: true }).waitFor();
    await page.reload();
    await page.getByTestId("stRadio").getByText("在线采集与状态估计", { exact: true }).click();
    await page.getByText("持久化采集与恢复", { exact: true }).click();
    await button("恢复历史采集").click();
    await button("启用采集窗口筛查").click();
    const restored = await evidence();
    assert.deepEqual(restored.windows, complete.windows);
    assert.deepEqual(restored.summary, complete.summary);
    assert.equal(restored.target_recording, complete.target_recording);
    assert.equal(await page.getByTestId("stException").count(), 0);
    await fs.writeFile(path.join(output, "acquisition-condition.json"), JSON.stringify(restored, null, 2));
    await page.locator(".st-key-vi_capture_condition_chart").scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, "acquisition-condition-restored.png") });
    if (relay) {
      const endpoint = page.getByRole("textbox", { name: "本机 WebSocket 采集桥" });
      await endpoint.fill(relay);
      await endpoint.press("Tab");
      await button("连接或续传本机采集").click();
      await page.getByText(/接收中 · 虚构模拟采集/).waitFor();
      await page.getByText(/有效 [1-9][0-9]* 窗 · 排除/).waitFor();
      await page.getByText("采集已结束。", { exact: true }).waitFor({ timeout: 45_000 });
      const bridged = await evidence();
      assert.deepEqual(bridged.windows, complete.windows);
      assert.equal(bridged.target_recording, complete.target_recording);
      assert.equal(await page.getByTestId("stException").count(), 0);
    }
    console.log("Edge " + browser.version() + ": simulated pause/resume and SQLite recovery produced identical window evidence.");
  } catch (error) {
    await page.screenshot({ path: path.join(output, "failure.png") }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
