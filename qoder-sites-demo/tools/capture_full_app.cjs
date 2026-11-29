/* Capture real screenshots of the full Python/Streamlit edition (public demo
   mode) into tmp/evidence-src for the hosted evidence gallery.

   Usage (repo root, server running at 127.0.0.1:8502 with RAIL_PUBLIC_DEMO=true):
     set RAIL_NODE_MODULES=<runtime>/node/node_modules
     node qoder-sites-demo/tools/capture_full_app.cjs
*/
const {chromium} = require(process.env.RAIL_NODE_MODULES + '/playwright');
const fs = require('fs');
const path = require('path');

const BASE = 'http://127.0.0.1:8502';
const OUT = path.join(__dirname, '..', '..', 'tmp', 'evidence-src');
const pages = [
  {name: '01-overview', page: '工作台首页', settle: 2600},
  {name: '02-linked', page: '联动分析', settle: 6500},
  {name: '03-wheelrail', page: '动力学仿真', settle: 4500, tab: '31 自由度'},
  {name: '04-vibration', page: '振动与频谱', settle: 6500},
  {name: '05-copilot', page: 'AI Copilot', settle: 4000},
  {name: '06-report', page: '分析报告', settle: 5000},
];

(async () => {
  fs.mkdirSync(OUT, {recursive: true});
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
    args: ['--no-sandbox', '--disable-gpu', '--no-first-run'],
  });
  const ctx = await browser.newContext({viewport: {width: 1536, height: 920}, deviceScaleFactor: 1.1});
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(String(e).slice(0, 160)));
  for (const spec of pages) {
    await p.goto(`${BASE}/?rail_page=${encodeURIComponent(spec.page)}`, {waitUntil: 'domcontentloaded', timeout: 30000});
    await p.waitForTimeout(spec.settle);
    if (spec.tab) {
      const tab = p.getByText(new RegExp(spec.tab)).last();
      if (await tab.count()) { await tab.click().catch(() => {}); await p.waitForTimeout(2500); }
    }
    await p.screenshot({path: path.join(OUT, `${spec.name}.png`), animations: 'disabled'});
    console.log('captured', spec.name);
  }
  await browser.close();
  if (errors.length) console.log('pageerrors:', errors.slice(0, 3));
})();
