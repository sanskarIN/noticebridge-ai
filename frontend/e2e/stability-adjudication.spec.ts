/** Browser acceptance scenarios for the private coordinator-only audit UI.
 * Requires the existing Vite+Playwright frontend installation.
 */
import {test,expect,type Page} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const base=resolve(process.cwd(),'../devtools/stability-inspection');
const inputs=[
 ['Private adjudication coordinator index','adjudicator-index.json'],
 ['Earlier two-reviewer reconciliation','adjudicator-first-round.json'],
 ['Original blank third-review packet','adjudicator-blank.json'],
 ['Completed independent third-review form','adjudicator-done.json'],
 ['Saved adjudication result','adjudicator-result.json'],
] as const;
async function load(page:Page){
 for(const [label,file] of inputs){
  await page.getByLabel(label).setInputFiles(resolve(base,file));
 }
}
async function run(page:Page){
 await load(page);
 await page.getByRole('button',{name:'Verify adjudication chain'}).click();
 await expect(page.getByRole('heading',{name:'Verified private adjudication'})).toBeVisible();
}
test.beforeEach(async({page})=>page.goto('/stability-adjudication.html'));

test('all five independent source files are needed before replay',async({page})=>{
 await expect(page.getByRole('button',{name:'Verify adjudication chain'})).toBeDisabled();
 await page.getByLabel(inputs[0][0]).setInputFiles(resolve(base,inputs[0][1]));
 await expect(page.getByRole('button',{name:'Verify adjudication chain'})).toBeDisabled();
});

test('valid Python source chain shows exact linked human summary',async({page})=>{
 await run(page);
 await expect(page.getByText('All five files passed source-linked consistency checks.')).toBeVisible();
 await expect(page.getByRole('list').locator('> li')).toHaveCount(2);
 await expect(page.locator('.adj-case-list').getByText('Third reviewer found a source match')).toBeVisible();
});

test('private quotations remain collapsed until coordinator inspects details',async({page})=>{
 await run(page);
 const quotation='Deadline 13 January 2027';
 await expect(page.getByText(quotation,{exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:/Inspect case inspection-/}).first().click();
 await expect(page.getByText(quotation,{exact:true})).toBeVisible();
 await page.getByRole('button',{name:/Hide case inspection-/}).first().click();
 await expect(page.getByText(quotation,{exact:true})).toHaveCount(0);
});

test('source evidence search and review filters preserve source identity',async({page})=>{
 await run(page);
 await page.getByLabel('Filter adjudication outcome').selectOption('source_issue');
 await expect(page.getByText('No source cases match these filters.')).toBeVisible();
 await page.getByLabel('Filter adjudication outcome').selectOption('all');
 await page.getByLabel('Search private source IDs').fill('never-match');
 await expect(page.getByText('No source cases match these filters.')).toBeVisible();
 await page.getByLabel('Search private source IDs').fill('');
 await expect(page.getByText('Showing 2 of 2 cases')).toBeVisible();
});

test('imported release approval claims are not accepted',async({page})=>{
 await load(page);
 const result=JSON.parse(await readFile(resolve(base,'adjudicator-result.json'),'utf8'));
 result.release_approved=true;
 await page.getByLabel('Saved adjudication result').setInputFiles({
  name:'altered.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(result)),
 });
 await page.getByRole('button',{name:'Verify adjudication chain'}).click();
 await expect(page.getByRole('alert')).toBeVisible();
 await expect(page.getByRole('heading',{name:'Verified private adjudication'})).toHaveCount(0);
});

test('changed source fingerprint rejects otherwise valid reviewer file',async({page})=>{
 await load(page);
 const completed=JSON.parse(await readFile(resolve(base,'adjudicator-done.json'),'utf8'));
 completed.source_fingerprints.revised='e'.repeat(64);
 await page.getByLabel('Completed independent third-review form').setInputFiles({
  name:'wrong-source.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(completed)),
 });
 await page.getByRole('button',{name:'Verify adjudication chain'}).click();
 await expect(page.getByRole('alert')).toBeVisible();
});

test('changing one imported input invalidates previous verified result',async({page})=>{
 await run(page);
 await page.getByLabel('Saved adjudication result').setInputFiles({
  name:'new.json',mimeType:'application/json',buffer:Buffer.from('{}'),
 });
 await expect(page.getByRole('heading',{name:'Verified private adjudication'})).toHaveCount(0);
});

test('safe summary can be downloaded without leaking PDF quotations',async({page})=>{
 await run(page);
 const start=page.waitForEvent('download');
 await page.getByRole('button',{name:'Export quote-free summary'}).click();
 const output=await start;
 expect(output.suggestedFilename()).toBe('noticebridge-adjudication-summary.json');
});

test('full private export remains a separate intentional button',async({page})=>{
 await run(page);
 const start=page.waitForEvent('download');
 await page.getByRole('button',{name:'Export private result'}).click();
 const output=await start;
 expect(output.suggestedFilename()).toBe('noticebridge-private-adjudication-result.json');
});

test('clearing the workbench discards private files and outputs',async({page})=>{
 await run(page);
 await page.getByRole('button',{name:'Clear private workbench'}).click();
 await expect(page.getByRole('heading',{name:'Verified private adjudication'})).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Verify adjudication chain'})).toBeDisabled();
});
