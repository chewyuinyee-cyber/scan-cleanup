// Optional browser check of the Scan Prep page (port 8600). Needs the server running and
// Playwright Chromium.  node scripts/scanprep-ui-smoke.mjs <scan1> <scan2> [screenshot-dir]
import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';

const [scanA, scanB, out = 'scanprep-screens'] = process.argv.slice(2);
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ headless: true, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1500, height: 920 } });
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
try {
  await page.goto('http://127.0.0.1:8600');
  await page.locator('#fileInput').setInputFiles([scanA, scanB]);
  await page.locator('#fileList .ref').waitFor();
  await page.getByLabel('Remove turntable / table / base plate').check();
  await page.locator('#jobName').fill('UI smoke');
  await page.screenshot({ path: `${out}/1-files.png` });
  await page.getByRole('button', { name: 'Clean & align' }).click();
  await page.locator('#jobTitle', { hasText: 'UI smoke' }).waitFor({ timeout: 60000 });
  await page.waitForTimeout(3000);
  await page.screenshot({ path: `${out}/2-preparing.png` });
  await page.getByRole('button', { name: 'Build merged mesh', exact: true }).waitFor({ timeout: 300000 });
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${out}/3-aligned.png` });

  await page.getByRole('button', { name: 'Manual align' }).click();
  await page.locator('#pickbar').waitFor();
  await page.waitForTimeout(1500);
  const box = await page.locator('#viewer canvas').first().boundingBox();
  // Click around until both sides have picks (points are dense, centre-ish clicks hit).
  for (const [fx, fy] of [[0.3, 0.5], [0.72, 0.5], [0.33, 0.4], [0.7, 0.42], [0.31, 0.6], [0.73, 0.58]]) {
    await page.mouse.click(box.x + box.width * fx, box.y + box.height * fy);
    await page.waitForTimeout(150);
  }
  await page.getByRole('button', { name: 'Y 90°' }).click();
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${out}/4-manual-picking.png` });
  console.log('pickbar:', (await page.locator('#pickbar .msg').innerText()).replace(/\s+/g, ' '));
  await page.getByRole('button', { name: 'Cancel' }).click();

  await page.getByRole('button', { name: 'Build merged mesh', exact: true }).click();
  await page.getByRole('link', { name: 'Download merged STL' }).waitFor({ timeout: 300000 });
  await page.waitForTimeout(3000);
  await page.screenshot({ path: `${out}/5-result.png` });
  console.log('result panel:', (await page.locator('.stats').innerText()).replace(/\s+/g, ' '));
} finally {
  console.log(errors.length ? 'PAGE ERRORS:\n' + errors.join('\n') : 'no page errors');
  await browser.close();
}
