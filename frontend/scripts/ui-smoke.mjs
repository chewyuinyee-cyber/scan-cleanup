// Optional browser integration check: install Playwright and its Chromium first.
import {chromium} from 'playwright';
import {fileURLToPath} from 'node:url';
import {mkdir} from 'node:fs/promises';
const browser=await chromium.launch({headless:true,args:['--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page=await browser.newPage({viewport:{width:1500,height:1000}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
try {
 await page.goto('http://127.0.0.1:8300');
 await page.locator('input[type=file]').setInputFiles(fileURLToPath(new URL('../../examples/synthetic-plate-mm.stl',import.meta.url)));
 await page.getByRole('button',{name:/Plane 1/}).waitFor({timeout:90000});
 await page.getByText('Planar reference tools / flat parts only',{exact:true}).click();
 await page.getByLabel('Confirm scan units',{exact:true}).selectOption('mm');
 await page.getByLabel('Thickness along green normal (mm)',{exact:true}).fill('4');
 await page.getByRole('button',{name:'Generate CAD reference'}).click();
 await page.getByRole('button',{name:/I reviewed the CAD/}).waitFor({timeout:90000});
 await page.getByRole('checkbox',{name:'Deviation'}).check();
 await page.mouse.move(650,400);await page.mouse.down();await page.mouse.move(730,450,{steps:10});await page.mouse.up();await page.mouse.wheel(0,-120);
 await page.getByRole('button',{name:/I reviewed the CAD/}).click();
 await page.getByRole('link',{name:/STEP/}).waitFor();
 const step=await page.getByRole('link',{name:/STEP/}).getAttribute('href');
 const response=await page.request.get(new URL(step,page.url()).href);
 if(!response.ok() || !(await response.text()).includes('ISO-10303-21')) throw Error('STEP download failed');
 if(await page.locator('canvas').count()!==1) throw Error('Viewer canvas missing');
 if(await page.locator('.viewer-error').count()) throw Error(await page.locator('.viewer-error').innerText());
 if(errors.length) throw Error(errors.join('\n'));
 await mkdir(new URL('../../artifacts/',import.meta.url),{recursive:true});
 await page.screenshot({path:fileURLToPath(new URL('../../artifacts/dashboard.png',import.meta.url)),fullPage:true});
 console.log('PASS: browser upload, analysis, plane selection, units, CAD, deviation, viewer interaction, approval, STEP download; no page errors.');
} finally {await browser.close();}
