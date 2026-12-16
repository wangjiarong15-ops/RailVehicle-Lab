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
    await require("./workspace_navigation.cjs").reveal(page, "虚拟传感器与实时孪生");
    await page.getByTestId("stSidebar").getByRole("button", {name: /虚拟传感器与实时孪生$/}).click();
    await page.getByText("注入模拟测量噪声",{exact:true}).click();
    await button("生成独立仿真与虚拟观测").click();
    await button("推进 0.25 秒").waitFor({timeout: 120_000});
    await button("推进 0.25 秒").click();
    await page.getByText("13 / 301", {exact: true}).waitFor();
    await button("接收或恢复实时播放").click();
    await button("模拟断连并暂停").click();
    await button("接收或恢复实时播放").click();
    await page.getByText("301 / 301", {exact: true}).waitFor();
    const evidence = JSON.parse(await download("下载状态估计证据", "state-estimate.json"));
    assert.equal(evidence.history.length, 301);
    assert.equal(evidence.inputs.source, "simulated");
    assert.ok(evidence.metrics.body_y.rmse < .005);
    assert.ok(evidence.metrics.normal_force.samples > 270);
    await download("下载原始传感器 JSONL", "sensors.jsonl");
    await page.locator(".st-key-xv_live_chart").scrollIntoViewIfNeeded();
    await capture("uncertainty");
    await page.locator(".st-key-xv_chart_group").getByRole("combobox").click();
    await page.getByText("车体三轴振动观测", {exact: true}).click();
    await page.getByText(/仅显示已收到的三轴观测采样点/).waitFor();
    await capture("vibration");
    await button("对比传感器布置").click();
    await page.getByText(/最低采样负担方案/).waitFor();
    await capture("sensor-layouts");
    await page.getByText("打开真值与估计三维同步回放", {exact: true}).click();
    const frame = page.frameLocator('iframe[title*="bogie_viewer"]').first();
    await frame.locator("#sim-next").click();
    assert.equal(await frame.locator("#sim-time").inputValue(), "1");
    assert.deepEqual(await frame.locator("#twin-panes span").allTextContents(), ["独立仿真真值", "估计与名义参考"]);
    const select = frame.locator("#lateral-signal");
    assert.equal(await select.inputValue(), "body_y_m");
    const options = await select.locator("option:not([hidden])").evaluateAll(items => items.map(x => x.value));
    assert.equal(new Set(options).size, options.length);
    for (const [key, group, factor] of [
      ["body_y_m","body_y",1000], ["roll_rad","body_roll",1000], ["front_wheel_y_m","wheel_y",1000],
      ["front_primary_m","primary_z",1000], ["support_side_l_m","secondary_z",1000],
      ["front_left_lateral_kn","lateral_force",.001], ["front_left_normal_kn","normal_force",.001],
    ]) {
      await select.selectOption(key);
      const expected = evidence.history[1].estimates[group].value * factor;
      const reading = (await frame.locator("#sim-values").innerText()).match(/估计 ([^ ]+)/);
      assert.ok(reading, key);
      assert.equal(Number(reading[1]), Number(expected.toPrecision(4)), key);
      assert.match(await frame.locator("#response-scale").innerText(), /实线仿真 · 虚线估计/);
    }
    await select.selectOption("wheel_unloading_percent");
    assert.match(await frame.locator("#response-scale").innerText(), /虚线混合参考/);
    await select.selectOption("front_left_normal_kn");
    await frame.locator("canvas").first().scrollIntoViewIfNeeded();
    assert.match(await frame.locator("#response-scale").innerText(), /静载 .* kN/);
    assert.ok(await frame.locator("#response-path").evaluate(path => path.getBBox().height > 10));
    await capture("sensor-twin");
    await button("在 Copilot 中分析本次状态").click();
    await page.getByText(evidence.evidence_id, {exact: true}).waitFor();
    const input = page.getByTestId("stChatInputTextArea");
    await input.fill("用虚拟传感器重算状态估计");
    await input.press("Enter");
    await page.getByText("用虚拟传感器重算状态估计", {exact: true}).waitFor();
    await button("返回虚拟传感器工作台").click();
    await page.getByText("导入历史或外部记录", {exact: true}).click();
    await page.locator(".st-key-xv_packet_file input[type=file]").setInputFiles(path.join(output, "sensors.jsonl"));
    await button("载入历史记录").click();
    await button("推进 0.25 秒").click();
    await page.getByText("13 / 301", {exact: true}).waitFor();
    const historical = JSON.parse(await download("下载状态估计证据", "historical-prefix.json"));
    assert.equal(historical.metrics, null);
    assert.deepEqual(historical.history, evidence.history.slice(0, 13));
    assert.equal(await page.getByTestId("stException").count(), 0);
    console.log("Edge " + browser.version() + ": simulated flow, disconnect/reconnect, 3D, Copilot and historical replay passed.");
  } catch (error) {
    await capture("failure").catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
