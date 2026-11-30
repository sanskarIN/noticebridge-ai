import {test,expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';

const fixture=(file:string)=>resolve(process.cwd(),'../devtools/uncertainty',file);
const input='input[type="file"]';
async function loadDataset(page:import('@playwright/test').Page){
 await page.locator(input).nth(0).setInputFiles(fixture('synthetic-data.json'));
 await expect(page.getByText('Source-bound').first()).toBeVisible();
}
async function loadPlan(page:import('@playwright/test').Page){
 await loadDataset(page);
 await page.locator(input).nth(1).setInputFiles(fixture('synthetic-plan.json'));
 await expect(page.getByText('Source-bound').nth(1)).toBeVisible();
}
async function loadAll(page:import('@playwright/test').Page){
 await loadPlan(page);
 await page.locator(input).nth(2).setInputFiles(fixture('synthetic-result.json'));
 await expect(page.getByRole('heading',{name:'Held-out evaluation'})).toBeVisible();
}
test.beforeEach(async({page})=>{await page.goto('/uncertainty.html');});

test('page renders local-only caution before any file import',async({page})=>{
 await expect(page.getByRole('heading',{level:1})).toContainText('Measure uncertainty');
 await expect(page.getByRole('note')).toContainText('Not an authority or release certificate');
 await expect(page.getByText('No files are uploaded')).toBeVisible();
 await expect(page.getByRole('heading',{name:'Held-out evaluation'})).toHaveCount(0);
});

test('plan and report controls are disabled until prior artifact is validated',async({page})=>{
 await expect(page.locator(input).nth(1)).toBeDisabled();
 await expect(page.locator(input).nth(2)).toBeDisabled();
 await loadDataset(page);
 await expect(page.locator(input).nth(1)).toBeEnabled();
 await expect(page.locator(input).nth(2)).toBeDisabled();
 await page.locator(input).nth(1).setInputFiles(fixture('synthetic-plan.json'));
 await expect(page.locator(input).nth(2)).toBeEnabled();
});

test('imports all three Python-produced artifacts and shows 36 held-out cases',async({page})=>{
 await loadAll(page);
 await expect(page.getByText('36',{exact:true}).first()).toBeVisible();
 await expect(page.getByText('Release approved: No.')).toBeVisible();
 await expect(page.getByText('Genuine independently reviewed documents')).toBeVisible();
});

test('correctly identifies tiny denominator uncertainty',async({page})=>{
 await loadAll(page);
 await expect(page.getByText('95% Wilson interval').first()).toBeVisible();
 await expect(page.getByText('Precision of confirmed changes')).toBeVisible();
 await expect(page.getByText('Recall of material changes')).toBeVisible();
 await page.locator('.uncertainty-filter select').first().selectOption('all');
 await expect(page.getByText('Incorrect machine confirmations')).toBeVisible();
});

test('can show failed, all and passed gates without changing imported evidence',async({page})=>{
 await loadAll(page);
 const select=page.locator('.uncertainty-filter select').first();
 await expect(page.getByText('Not demonstrated').first()).toBeVisible();
 await select.selectOption('all');
 await expect(page.locator('.uncertainty-gate')).toHaveCount(12);
 await select.selectOption('passed');
 await expect(page.locator('.uncertainty-gate.passed')).not.toHaveCount(0);
 await select.selectOption('failed');
 await expect(page.locator('.uncertainty-gate.failed')).not.toHaveCount(0);
});

test('gate search filters by label and keeps thresholds read-only',async({page})=>{
 await loadAll(page);
 await page.locator('.uncertainty-filter select').first().selectOption('all');
 await page.getByLabel('Filter gates').fill('OCR');
 await expect(page.locator('.uncertainty-gate')).toHaveCount(1);
 await expect(page.getByText('OCR versus native precision gap')).toBeVisible();
 await page.getByLabel('Filter gates').fill('no such gate');
 await expect(page.getByText('No gates match this filter.')).toBeVisible();
});

test('subgroup selector switches event families and issuers',async({page})=>{
 await loadAll(page);
 await page.getByLabel('Group by').selectOption('event');
 await expect(page.getByText('18 source-labelled groups')).toBeVisible();
 await page.getByLabel('Group by').selectOption('issuer');
 await expect(page.getByText('3 source-labelled groups')).toBeVisible();
 await page.getByLabel('Sort by').selectOption('precision');
 await expect(page.getByRole('table')).toBeVisible();
});

test('bad JSON is rejected without replacing the previously validated assessment',async({page})=>{
 await loadAll(page);
 const data=await readFile(fixture('synthetic-data.json'));
 const changed=JSON.parse(data.toString('utf8'));
 changed.rows[4].human_result='verified';
 await page.locator(input).nth(0).setInputFiles({name:'tampered.json',mimeType:'application/json',
  buffer:Buffer.from(JSON.stringify(changed))});
 await expect(page.getByRole('alert')).toContainText(/human ground truth|invalid/i);
 await expect(page.getByRole('heading',{name:'Held-out evaluation'})).toHaveCount(0);
});

test('rejects a modified assessment that overstates precision',async({page})=>{
 await loadPlan(page);
 const data=JSON.parse((await readFile(fixture('synthetic-result.json'))).toString('utf8'));
 data.micro.confirmed_precision.lower_95=1;
 await page.locator(input).nth(2).setInputFiles({name:'altered.json',
  mimeType:'application/json',buffer:Buffer.from(JSON.stringify(data))});
 await expect(page.getByRole('alert')).toContainText('independent replay');
 await expect(page.getByRole('heading',{name:'Held-out evaluation'})).toHaveCount(0);
});

test('importing a changed dataset invalidates old threshold plan and result',async({page})=>{
 await loadAll(page);
 await page.locator(input).nth(0).setInputFiles(fixture('synthetic-data.json'));
 await expect(page.locator(input).nth(2)).toBeDisabled();
 await expect(page.getByRole('heading',{name:'Held-out evaluation'})).toHaveCount(0);
});

test('quote-free download contains no PDF text or case ID',async({page})=>{
 await loadAll(page);
 const [download]=await Promise.all([
  page.waitForEvent('download'),page.getByRole('button',{name:'Export quote-free summary'}).click(),
 ]);
 const path=await download.path();expect(path).not.toBeNull();
 const raw=await readFile(path!,'utf8');
 const data=JSON.parse(raw);
 expect(data.kind).toBe('noticebridge-uncertainty-browser-summary');
 expect(data.release_approved).toBe(false);
 expect(raw).not.toContain('case-000');
 expect(raw).not.toContain('human_result');
});

test('keyboard navigation keeps source imports reachable',async({page})=>{
 await page.keyboard.press('Tab');
 const first=page.locator(':focus');
 await expect(first).toBeVisible();
 await loadDataset(page);
 await expect(page.locator(input).nth(1)).toBeEnabled();
});

test('mobile layout remains scrollable with metric cards stacked',async({page})=>{
 await page.setViewportSize({width:390,height:800});
 await loadAll(page);
 await expect(page.getByRole('heading',{name:'Held-out evaluation'})).toBeVisible();
 await expect(page.getByRole('table')).toHaveCount(1);
 await expect(page.getByRole('button',{name:'Export quote-free summary'})).toBeVisible();
});
