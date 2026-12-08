// Screenshot the aligned-scan view of every job (same camera) for before/after comparisons.
// node scripts/scanprep-compare-shots.mjs <base-url> <screenshot-dir>
import { chromium } from 'playwright';
const [base, out] = process.argv.slice(2);
const browser = await chromium.launch({ headless: true, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1500, height: 920 } });
await page.goto(base);
await page.locator('#jobList li[data-id]').first().waitFor();
const ids = await page.locator('#jobList li[data-id]').evaluateAll((els) => els.map((e) => [e.dataset.id, e.innerText.split('\n')[0]]));
for (const [id, name] of ids) {
  await page.locator(`#jobList li[data-id="${id}"]`).click();
  await page.locator('.scan').first().waitFor();
  await page.waitForTimeout(3500);
  const box = await page.locator('#viewer canvas').first().boundingBox();
  // zoom in on the middle a little for detail
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  for (let k = 0; k < 4; k++) { await page.mouse.wheel(0, -300); await page.waitForTimeout(150); }
  await page.waitForTimeout(800);
  await page.locator('#viewer').screenshot({ path: `${out}/cmp-${process.env.SHOT_TAG || ''}${name.replace(/\W+/g, '_')}.png` });
  console.log('shot', name);
}
await browser.close();
