// Runs Auto-mark junk on every scan of the first job and reports what it would mark (no delete).
// node scripts/scanprep-automark-check.mjs <base-url> [screenshot-dir]
import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';

const [base = 'http://127.0.0.1:8600', out = 'scanprep-screens'] = process.argv.slice(2);
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ headless: true, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1500, height: 920 } });
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
try {
  await page.goto(base);
  await page.locator('.scan').first().waitFor();
  const names = await page.locator('.scan .nm').allInnerTexts();
  for (const [k, name] of names.entries()) {
    await page.locator('.scan', { hasText: name }).getByRole('button', { name: /Cut junk/ }).click();
    await page.locator('#pickbar').waitFor();
    await page.waitForTimeout(1200);
    await page.getByRole('button', { name: /Auto-mark junk/ }).click();
    await page.waitForTimeout(500);
    const toastText = await page.locator('.toast').last().innerText().catch(() => '');
    console.log(`${name}: ${toastText.replace(/\s+/g, ' ')}`);
    await page.screenshot({ path: `${out}/am-${k}.png` });
    await page.getByRole('button', { name: 'Cancel' }).click();
    await page.waitForTimeout(800);
  }
} finally {
  console.log(errors.length ? 'PAGE ERRORS:\n' + errors.join('\n') : 'no page errors');
  await browser.close();
}
