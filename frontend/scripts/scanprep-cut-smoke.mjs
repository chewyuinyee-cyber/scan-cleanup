// Browser check of the hand-cut tool on an existing aligned job: two loops, each deleted,
// save, then a separate Auto realign.
// node scripts/scanprep-cut-smoke.mjs <base-url> <scan-name> [screenshot-dir]
import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';

const [base = 'http://127.0.0.1:8600', scanName, out = 'scanprep-screens'] = process.argv.slice(2);
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ headless: true, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1500, height: 920 } });
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
const bar = async () => (await page.locator('#pickbar').innerText()).replace(/\s+/g, ' ');

async function loop(fx, fy, fr) {
  const box = await page.locator('#viewer canvas').first().boundingBox();
  const cx = box.x + box.width * fx, cy = box.y + box.height * fy, r = box.height * fr;
  await page.mouse.move(cx + r, cy);
  await page.mouse.down();
  for (let a = 0; a <= Math.PI * 2 + 0.01; a += 0.15) await page.mouse.move(cx + r * Math.cos(a), cy + r * Math.sin(a));
  await page.mouse.up();
  await page.waitForTimeout(400);
}

try {
  await page.goto(base);
  const card = page.locator('.scan', { hasText: scanName });
  await card.getByRole('button', { name: /Cut junk/ }).click();
  await page.locator('#pickbar').waitFor();
  await page.waitForTimeout(1500);

  await loop(0.3, 0.42, 0.13);
  console.log('after loop 1:', await bar());
  await page.screenshot({ path: `${out}/cut-1-marked.png` });
  await page.keyboard.press('Delete');                       // keyboard delete
  await page.waitForTimeout(300);
  console.log('after delete 1:', await bar());
  await loop(0.62, 0.7, 0.1);
  await page.getByRole('button', { name: /Delete .*red/ }).click();   // button delete
  await page.waitForTimeout(300);
  console.log('after delete 2:', await bar());
  await loop(0.5, 0.2, 0.05);
  await page.getByRole('button', { name: 'Undo' }).click();          // undo the third loop
  await page.waitForTimeout(300);
  console.log('after undo:', await bar());
  await page.screenshot({ path: `${out}/cut-2-deleted.png` });

  await page.getByRole('button', { name: /Save cuts/ }).click();
  await page.locator('.scan', { hasText: 'Points changed' }).waitFor({ timeout: 120000 });
  await page.waitForTimeout(2000);
  await page.screenshot({ path: `${out}/cut-3-saved.png` });
  console.log('card after save:', (await card.innerText()).replace(/\s+/g, ' '));

  await card.getByRole('button', { name: 'Auto realign' }).click();
  await page.locator('.scan', { hasText: 'Points changed' }).waitFor({ state: 'detached', timeout: 300000 });
  await page.waitForTimeout(2000);
  console.log('card after realign:', (await card.innerText()).replace(/\s+/g, ' '));
  await page.screenshot({ path: `${out}/cut-4-realigned.png` });
} finally {
  console.log(errors.length ? 'PAGE ERRORS:\n' + errors.join('\n') : 'no page errors');
  await browser.close();
}
