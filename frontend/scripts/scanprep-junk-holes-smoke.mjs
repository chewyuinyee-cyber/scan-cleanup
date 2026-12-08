// Browser check: auto-mark junk on every scan, delete + save, re-align, build, then patch holes.
// node scripts/scanprep-junk-holes-smoke.mjs <base-url> [screenshot-dir]
import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';

const [base = 'http://127.0.0.1:8600', out = 'scanprep-screens'] = process.argv.slice(2);
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ headless: true, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1500, height: 920 } });
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
const status = () => page.locator('#jobStatus').innerText();
const idle = async (timeout = 600000) => {
  await page.waitForTimeout(1500);
  const t0 = Date.now();
  while (/ing/.test(await status())) { if (Date.now() - t0 > timeout) throw new Error('timeout'); await page.waitForTimeout(1500); }
};

try {
  await page.goto(base);
  await page.locator('.scan').first().waitFor();
  await page.screenshot({ path: `${out}/jh-0-aligned.png` });
  const names = await page.locator('.scan .nm').allInnerTexts();
  for (const [k, name] of names.entries()) {
    const card = page.locator('.scan', { hasText: name });
    await card.getByRole('button', { name: /Cut junk/ }).click();
    await page.locator('#pickbar').waitFor();
    await page.waitForTimeout(1200);
    const t0 = Date.now();
    await page.getByRole('button', { name: /Auto-mark junk/ }).click();
    await page.waitForTimeout(300);
    const bar = (await page.locator('#pickbar').innerText()).replace(/\s+/g, ' ');
    console.log(`${name}: auto-mark ${Date.now() - t0} ms ->`, bar.match(/Delete [\d,]* ?red/)?.[0]);
    await page.screenshot({ path: `${out}/jh-1-automark-${k}.png` });
    if (await page.getByRole('button', { name: /Delete [\d,]+ red/ }).count()) {
      await page.keyboard.press('Delete');
      await page.getByRole('button', { name: /Save cuts/ }).click();
      await idle();
    } else {
      await page.getByRole('button', { name: 'Cancel' }).click();
    }
  }
  // Re-align everything that was flagged.
  for (let guard = 0; guard < 6; guard++) {
    const flagged = page.locator('.scan', { hasText: 'Points changed' });
    if (!(await flagged.count())) break;
    await flagged.first().getByRole('button', { name: 'Auto realign' }).click();
    await idle();
  }
  for (const name of names) console.log('card:', (await page.locator('.scan', { hasText: name }).innerText()).replace(/\s+/g, ' ').slice(0, 170));
  await page.locator('#viewAligned').click();
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${out}/jh-2-cleaned.png` });

  await page.getByRole('button', { name: /Build merged mesh|Rebuild merged mesh/ }).last().click();
  await idle();
  await page.waitForTimeout(3000);
  await page.screenshot({ path: `${out}/jh-3-merged.png` });
  console.log('result:', (await page.locator('.stats').innerText()).replace(/\s+/g, ' '));

  await page.getByRole('button', { name: /Patch holes/ }).click();
  await page.locator('#patchMax').waitFor();
  await page.waitForTimeout(1500);
  console.log('patch bar:', (await page.locator('#pickbar .msg').innerText()).replace(/\s+/g, ' ').slice(0, 90));
  await page.locator('#patchMax').fill('25');
  await page.getByRole('button', { name: 'Select', exact: true }).click();
  await page.screenshot({ path: `${out}/jh-4-holes.png` });
  await page.getByRole('button', { name: /Patch \d+ hole/ }).click();
  await idle();
  await page.waitForTimeout(3000);
  await page.screenshot({ path: `${out}/jh-5-patched.png` });
  console.log('after patch:', (await page.locator('.stats').innerText()).replace(/\s+/g, ' '));
} finally {
  console.log(errors.length ? 'PAGE ERRORS:\n' + errors.join('\n') : 'no page errors');
  await browser.close();
}
