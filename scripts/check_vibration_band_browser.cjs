// Real Streamlit reruns with a fictional 100 Hz, 3000-sample record.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, output] = process.argv.slice(2);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  await fs.mkdir(output, {recursive: true});
  const browser = await chromium.launch({executablePath: process.env.RAIL_BROWSER_PATH, headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1080}});
  const capture = name => page.screenshot({path: path.join(output,name+".png")});
  const psd = page.locator(".st-key-vibration_psd .js-plotly-plot");
  const calculate = page.locator(".st-key-vibration_calculate button");
  const band = async (low,high) => {
    for (const [key,value] of [["low",low],["high",high]]) {
      const input = page.locator(".st-key-vibration_band_"+key+" input");
      await input.fill(String(value));
      await input.press("Enter");
      await psd.waitFor({state:"detached"});
    }
    await calculate.click();
    await page.getByText("3000",{exact:true}).waitFor();
  };
  try {
    await page.goto(url);
    await require("./workspace_navigation.cjs").reveal(page, "振动与频谱");
    await page.getByTestId("stSidebar").getByRole("button",{name:/振动与频谱$/}).click();
    await page.locator(".st-key-vibration_source").getByText("内置高频虚构信号",{exact:true}).click();
    await page.getByText(/100 Hz、30 秒虚构数据/).waitFor();
    await calculate.click();
    await psd.waitFor();
    await band(3.905,3.907);
    await page.getByText(/没有整段 FFT 频点/).waitFor();
    await psd.evaluate(el=>el.scrollIntoView({block:"center"}));
    assert.deepEqual(await psd.evaluate(el=>el.data.map(trace=>Array.from(trace.x))),[[3.90625],[3.90625]]);
    assert.equal(await page.locator(".st-key-vibration_spectrum").count(),0);
    assert.equal(await page.getByText("无非零振动",{exact:true}).count(),0);
    await capture("welch-only");
    await band(3.3,3.31);
    const notice = page.getByText(/没有 Welch 频点，已保留时域指标/);
    await notice.evaluate(el=>el.scrollIntoView({block:"center"}));
    await page.getByRole("heading",{name:"未加权时域指标"}).waitFor();
    await page.getByRole("button",{name:"生成实验 PDF"}).waitFor();
    assert.equal(await page.locator(".st-key-vibration_psd,.st-key-vibration_fft").count(),0);
    assert.equal(await page.getByTestId("stException").count(),0);
    await capture("time-domain");
    console.log("Browser "+browser.version()+" passed: two 3.90625 Hz Welch points, no false FFT zero, time-domain fallback, 3000 rows.");
  } catch (error) {
    await capture("failure").catch(()=>{});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error=>{console.error(error);process.exitCode=1;});
