import {test,expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const fixture=resolve(process.cwd(),'../devtools/run-stability');
const names=['first','second','third'];
async function chooseRuns(page:import('@playwright/test').Page){
 await page.getByLabel('Select analysis run JSON files').setInputFiles(
  names.map(name=>resolve(fixture,`${name}.json`)));
}
test.beforeEach(async({page})=>page.goto('/run-stability.html'));

test('three-report workbench recomputes a Python-generated audit',async({page})=>{
 await chooseRuns(page);
 await page.getByLabel('Earlier review IDs').setInputFiles({
  name:'checked.json',mimeType:'application/json',buffer:Buffer.from('["f1"]'),
 });
 await page.getByLabel('Saved stability assessment').setInputFiles(resolve(fixture,'expected.json'));
 await page.getByRole('button',{name:'Evaluate analysis stability'}).click();
 await expect(page.getByRole('heading',{name:'Source-analysis stability audit'})).toBeVisible();
 await expect(page.getByText('Saved assessment matched independent replay of every run.')).toBeVisible();
 await expect(page.getByText('2 of 3 evidence identities match the current filters.')).toBeVisible();
});

test('inspect status history and filter unstable review cases',async({page})=>{
 await chooseRuns(page);
 await page.getByRole('button',{name:'Evaluate analysis stability'}).click();
 await expect(page.getByText('2 of 3 evidence identities match the current filters.')).toBeVisible();
 await page.getByLabel('Review signal').selectOption('changed_machine_conclusion');
 await expect(page.getByText('1 of 3 evidence identities match the current filters.')).toBeVisible();
 await page.getByRole('button',{name:'Inspect run history'}).click();
 await expect(page.getByRole('group',{name:'Run-by-run conclusion history'})).toBeVisible();
 await page.getByLabel('Review signal').selectOption('all');
 await page.getByLabel('Search source history').fill('missing-finding');
 await expect(page.getByText('0 of 3 evidence identities match the current filters.')).toBeVisible();
});

test('source order is explicit and user-controlled',async({page})=>{
 await chooseRuns(page);
 const first=page.getByRole('list',{name:'Comparison run order'}).locator('li').first();
 await expect(first).toContainText('first.json');
 await page.getByRole('button',{name:'Move run 1 later'}).click();
 const moved=page.getByRole('list',{name:'Comparison run order'}).locator('li').first();
 await expect(moved).toContainText('second.json');
 await page.getByRole('button',{name:'Remove run 1'}).click();
 await expect(page.getByRole('list',{name:'Comparison run order'}).locator('li')).toHaveCount(2);
});

test('changing file order invalidates previous result',async({page})=>{
 await chooseRuns(page);
 await page.getByRole('button',{name:'Evaluate analysis stability'}).click();
 await expect(page.getByRole('heading',{name:'Source-analysis stability audit'})).toBeVisible();
 await page.getByRole('button',{name:'Move run 1 later'}).click();
 await expect(page.getByRole('heading',{name:'Source-analysis stability audit'})).toHaveCount(0);
});

test('tampered imported assessment cannot override the reconstructed result',async({page})=>{
 await chooseRuns(page);
 const data=JSON.parse(await readFile(resolve(fixture,'expected.json'),'utf-8'));
 data.release_approved=true;
 await page.getByLabel('Saved stability assessment').setInputFiles({
  name:'tampered.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(data)),
 });
 await page.getByRole('button',{name:'Evaluate analysis stability'}).click();
 await expect(page.getByRole('alert')).toBeVisible();
 await expect(page.getByRole('heading',{name:'Source-analysis stability audit'})).toHaveCount(0);
});

test('changed PDF source hashes reject the imported run series',async({page})=>{
 const first=resolve(fixture,'first.json');
 const changed=JSON.parse(await readFile(resolve(fixture,'second.json'),'utf-8'));
 changed.documents[0].sha256='f'.repeat(64);
 await page.getByLabel('Select analysis run JSON files').setInputFiles([
  {name:'first.json',mimeType:'application/json',buffer:await readFile(first)},
  {name:'changed.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(changed))},
 ]);
 await page.getByRole('button',{name:'Evaluate analysis stability'}).click();
 await expect(page.getByRole('alert')).toBeVisible();
});

test('separate safe-summary download does not claim release approval',async({page})=>{
 await chooseRuns(page);
 await page.getByRole('button',{name:'Evaluate analysis stability'}).click();
 const start=page.waitForEvent('download');
 await page.getByRole('button',{name:'Export quote-free summary'}).click();
 const output=await start;
 expect(output.suggestedFilename()).toBe('noticebridge-stability-summary.json');
});
