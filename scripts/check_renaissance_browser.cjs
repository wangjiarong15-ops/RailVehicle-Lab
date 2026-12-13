// Isolated local server with the same two synthetic batches for both captures.
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const [url, out] = process.argv.slice(2);
assert.equal(new URL(url).hostname, "127.0.0.1");
const pages = {home:"平台首页", data:"CSV 数据导入", analysis:"运行分析", report:"分析报告",
  lab:"实测数据实验室", condition:"车辆状态监测", simulation:"动力学仿真", ai:"RailVehicle Copilot",
  twin:"数字孪生工作台", bogie:"三维转向架仿真"};
async function main() {
  await fs.mkdir(out,{recursive:true});
  const browser=await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,
    args:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  const stats=[];
  try {
    for(const [width,height,theme] of [[1366,768,"dark"],[1920,1080,"light"]]) {
      const page=await browser.newPage({viewport:{width,height},colorScheme:theme});
      await page.route("**/*", r=>new URL(r.request().url()).origin===new URL(url).origin ||
        /^(data:|blob:)/.test(r.request().url()) ? r.continue():r.abort());
      for(const [name,route] of Object.entries(pages)) {
        const target=new URL(url);
        target.searchParams.set("rail_page",route);
        target.searchParams.set("embed_options",theme+"_theme");
        await page.goto(target.href);
        const main=page.getByTestId("stMain");
        await page.locator('[class*="st-key-nav_"] button[data-testid=stBaseButton-primary]').first().waitFor();
        await main.getByRole("heading").first().waitFor();
        await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
        if (["home","analysis"].includes(name)) await main.locator(".js-plotly-plot .main-svg").first().waitFor();
        await main.evaluate(node=>node.scrollTop=0);
        if(name==="bogie") await page.frameLocator('iframe[title*="bogie_viewer"]').first().locator("#workbench[data-model=glb]").waitFor();
        await page.evaluate(()=>document.fonts.ready);
        await page.screenshot({path:path.join(out,width+"-"+name+".png"),animations:"disabled"});
        assert.equal(await page.getByTestId("stException").count(),0,name);
        const active = page.locator('[class*="st-key-nav_"] button[data-testid=stBaseButton-primary]');
        assert.equal(await active.count(),1);
        const labels = {home:"工作台首页",data:"数据导入",ai:"AI 助手",twin:"数字孪生",bogie:"三维转向架"};
        assert((await active.innerText()).trim().endsWith(labels[name] || route),route);
        const metrics=await main.evaluate(n=>({overflow:n.scrollWidth-n.clientWidth,height:n.scrollHeight,
          captions:[...n.querySelectorAll('[data-testid="stCaptionContainer"]')].filter(e=>e.checkVisibility()).reduce((s,e)=>s+e.innerText.length,0)}));
        assert(metrics.overflow<=1, name);
        const buttons=await page.locator('[class*="st-key-nav_"] button:visible').count();
        stats.push({width,name,buttons,...metrics});
        await fs.writeFile(path.join(out,"summary.json"),JSON.stringify(stats,null,2));
      }
      await page.close();
    }
    console.log("Edge "+browser.version()+" verified "+stats.length+" layouts.");
  } finally {await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
