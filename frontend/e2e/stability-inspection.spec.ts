/** Blinded human-review browser acceptance scenarios.
 *
 * These tests deliberately never assert issuer authentication or model
 * accuracy. Packet fixtures contain only fictional, local notice passages.
 */
import {test,expect,type Page} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const folder=resolve(process.cwd(),'../devtools/stability-inspection');
const original=resolve(folder,'reviewer-a.json');
const third=resolve(folder,'adjudicator-blank.json');
async function load(page:Page,path=original){
 await page.getByLabel('Reviewer packet JSON').setInputFiles(path);
}
async function importInMemory(page:Page,value:unknown){
 await page.getByLabel('Reviewer packet JSON').setInputFiles({
  name:'review-local.json',mimeType:'application/json',
  buffer:Buffer.from(JSON.stringify(value)),
 });
}
test.beforeEach(async({page})=>page.goto('/stability-inspection.html'));

test('reviewer interface makes source-blinding explicit',async({page})=>{
 await expect(page.getByRole('heading',{name:'Inspect the source, not the model’s prediction'}))
  .toBeVisible();
 await expect(page.getByText('Private materials.')).toBeVisible();
 await expect(page.getByText('coordinator’s private mapping')).toBeVisible();
});

test('Python-generated independent packet opens for anonymous reviewer-a',async({page})=>{
 await load(page);
 await expect(page.getByRole('heading',{name:'Reviewer slot: reviewer-a'})).toBeVisible();
 await expect(page.getByText('Cases 0/3 fully inspected')).toBeVisible();
 await expect(page.getByRole('button',{name:'Mark independent inspection complete'})).toBeDisabled();
});

test('third reviewer gets the same blind UI without previous judgments',async({page})=>{
 await load(page,third);
 await expect(page.getByRole('heading',{name:'Reviewer slot: adjudicator'})).toBeVisible();
 await expect(page.getByText('Cases 0/2 fully inspected')).toBeVisible();
 await expect(page.getByText('reviewer_disagreement')).toHaveCount(0);
 await expect(page.getByText('confirmed_change')).toHaveCount(0);
});

test('case navigation retains separate answers and source quotations',async({page})=>{
 await load(page);
 await expect(page.getByText('Case 1 of 3')).toBeVisible();
 await page.getByLabel('Inspection notes for case 1').fill('Manual verification pending');
 await page.getByRole('button',{name:'Next case'}).click();
 await expect(page.getByText('Case 2 of 3')).toBeVisible();
 await page.getByRole('button',{name:'Previous case'}).click();
 await expect(page.getByLabel('Inspection notes for case 1')).toHaveValue('Manual verification pending');
});

test('without matching PDF files a human attestation cannot be checked',async({page})=>{
 await load(page);
 await expect(page.getByLabel('Visually inspected source for case 1')).toBeDisabled();
 await page.getByLabel('Quotation check for case 1').selectOption('present');
 await page.getByLabel('Requirement context for case 1').selectOption('same_requirement');
 await expect(page.getByRole('button',{name:'Mark independent inspection complete'})).toBeDisabled();
});

test('a substituted source PDF cannot pass source-byte verification',async({page})=>{
 await load(page);
 await page.getByLabel('original source PDF').setInputFiles({
  name:'not-the-source.pdf',mimeType:'application/pdf',
  buffer:Buffer.from('%PDF-1.7\n% fake source\n'),
 });
 await expect(page.getByRole('alert')).toContainText('source PDF SHA-256');
 await expect(page.getByText('Not yet verified')).toHaveCount(2);
});

test('a non-PDF input cannot be used as evidence',async({page})=>{
 await load(page);
 await page.getByLabel('revised source PDF').setInputFiles({
  name:'fake.pdf',mimeType:'application/pdf',buffer:Buffer.from('not a PDF'),
 });
 await expect(page.getByRole('alert')).toBeVisible();
 await expect(page.getByRole('button',{name:'Mark independent inspection complete'})).toBeDisabled();
});

test('reviewer can export a private unfinished draft explicitly',async({page})=>{
 await load(page);
 await page.getByLabel('Inspection notes for case 1').fill('Check table header');
 const event=page.waitForEvent('download');
 await page.getByRole('button',{name:'Save private draft JSON'}).click();
 const file=await event;
 expect(file.suggestedFilename()).toBe('noticebridge-reviewer-a-draft.json');
});

test('a separate status export does not imply human verification',async({page})=>{
 await load(page);
 const download=page.waitForEvent('download');
 await page.getByRole('button',{name:'Export quote-free status summary'}).click();
 const exported=await download;
 expect(exported.suggestedFilename()).toBe('noticebridge-reviewer-a-summary.json');
 await expect(page.getByText('Review incomplete')).toBeVisible();
});

test('a tampered quotation is not imported as a valid source',async({page})=>{
 const raw=JSON.parse(await readFile(original,'utf8'));
 raw.cases[0].source_references[0].quote='Notice date replaced by attacker';
 await importInMemory(page,raw);
 await expect(page.getByRole('alert')).toBeVisible();
 await expect(page.getByRole('heading',{name:'Reviewer slot: reviewer-a'})).toHaveCount(0);
});

test('source authority assertions from a forged packet fail closed',async({page})=>{
 const raw=JSON.parse(await readFile(original,'utf8'));
 raw.authority_verified=true;
 await importInMemory(page,raw);
 await expect(page.getByRole('alert')).toBeVisible();
 await expect(page.getByRole('button',{name:'Mark independent inspection complete'})).toHaveCount(0);
});

test('import rejects coordinator-only risk fields in blinded review forms',async({page})=>{
 const raw=JSON.parse(await readFile(original,'utf8'));
 raw.machine_status='confirmed_change';
 await importInMemory(page,raw);
 await expect(page.getByRole('alert')).toBeVisible();
});

test('changing the source questionnaire resets the previous review',async({page})=>{
 await load(page);
 await page.getByLabel('Inspection notes for case 1').fill('Unsaved comment');
 await load(page,third);
 await expect(page.getByRole('heading',{name:'Reviewer slot: adjudicator'})).toBeVisible();
 await expect(page.getByLabel('Inspection notes for case 1')).toHaveValue('');
});

test('unknown reviewer slot is not accepted',async({page})=>{
 const raw=JSON.parse(await readFile(original,'utf8'));
 raw.reviewer_slot='coordinator';
 await importInMemory(page,raw);
 await expect(page.getByRole('alert')).toBeVisible();
});

test('a prefilled human judgment cannot masquerade as an initial blind packet',async({page})=>{
 const raw=JSON.parse(await readFile(original,'utf8'));
 raw.answers[0].quotation_check='present';
 await importInMemory(page,raw);
 await expect(page.getByRole('alert')).toBeVisible();
});

test('private reviewer notes do not create issuer verification',async({page})=>{
 await load(page);
 await page.getByLabel('Inspection notes for case 1').fill('Evidence uncertain');
 await expect(page.getByText('No issuer authority claim')).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Mark independent inspection complete'})).toBeDisabled();
});
