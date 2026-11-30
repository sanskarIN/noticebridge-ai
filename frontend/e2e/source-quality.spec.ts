import {expect,test} from '@playwright/test';
import {resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {readFile} from 'node:fs/promises';

const ROOT=resolve(fileURLToPath(new URL('.', import.meta.url)),'../../devtools');
const PACKET=resolve(ROOT,'review/synthetic-packet.json');
const EMPTY=resolve(ROOT,'corrections/empty.json');
const FLAGGED=resolve(ROOT,'corrections/flagged.json');
const REVISED=resolve(ROOT,'corrections/real-revised.pdf');
const ASSESS=resolve(ROOT,'quality/flagged.json');
const TRACE=resolve(ROOT,'traceability/partial.json');

async function setup(page:import('@playwright/test').Page,ledger=FLAGGED){
  await page.goto('/source-quality.html');
  await page.getByLabel('Blinded source packet JSON').setInputFiles(PACKET);
  await page.getByLabel('Human source anomaly ledger JSON').setInputFiles(ledger);
  await page.getByRole('button',{name:'Build source inspection queue'}).click();
  await expect(page.getByRole('heading',{name:'Evidence quality assessment'})).toBeVisible();
}

test.describe('Source quality evidence review workspace',()=>{
  test('starts with no private data, no automatic authority or release',async({page})=>{
    await page.goto('/source-quality.html');
    await expect(page.getByRole('heading',{name:/Find source evidence that still needs human attention/}))
      .toBeVisible();
    await expect(page.getByText(/Coordinator-only workflow/)).toBeVisible();
    await expect(page.getByText(/No quality assessment loaded/)).toBeVisible();
    await expect(page.getByRole('button',{name:'Build source inspection queue'})).toBeDisabled();
    await expect(page.getByLabel('Human source anomaly ledger JSON')).toBeDisabled();
  });

  test('loads exact packet and correction history before producing priorities',async({page})=>{
    await setup(page);
    await expect(page.getByText(/5 cases/).first()).toBeVisible();
    await expect(page.getByText(/Correction history loaded/)).toBeVisible();
    await expect(page.getByRole('heading',{name:'Review priority queue'})).toBeVisible();
    await expect(page.locator('.quality-metrics > div').filter({hasText:'Open source anomalies'})).toContainText('1');
    await expect(page.getByText('Showing 5 of 5 matching cases')).toBeVisible();
  });

  test('gives affected source issues highest review priority',async({page})=>{
    await setup(page);
    const first=page.locator('.quality-case').first();
    await expect(first).toContainText('Open human-reported source anomaly');
    await expect(first).toContainText('Source inspection blocks this case');
    // Anomaly identifiers remain intentionally collapsed until inspected.
    await first.getByRole('button', {name:'Inspect source references'}).click();
    await expect(first).toContainText('source-issue');
  });

  test('does not equate an empty source anomaly log with verified sources',async({page})=>{
    await setup(page,EMPTY);
    await expect(page.locator('.quality-flags').getByText(/No independent source anomaly assessment was recorded/).first())
      .toBeVisible();
    await expect(page.getByText(/No automated output establishes notice issuer authority/))
      .toHaveCount(0);
    await expect(page.getByText(/An unreported anomaly is not proof/i)).toBeVisible();
  });

  test('filters by source review priority, anomaly type, and PDF role',async({page})=>{
    await setup(page);
    await page.locator('.quality-filters select').nth(0).selectOption('blocked');
    await expect(page.getByText('Showing 1 of 1 matching cases')).toBeVisible();
    await page.locator('.quality-filters select').nth(2).selectOption('original');
    await expect(page.getByText('Showing 0 of 0 matching cases')).toBeVisible();
    await page.getByRole('button',{name:'Clear filters'}).click();
    await expect(page.getByText('Showing 5 of 5 matching cases')).toBeVisible();
  });

  test('can inspect quotation hashes and exact source pages with no PDF loaded',async({page})=>{
    await setup(page);
    const first=page.locator('.quality-case').first();
    await first.getByRole('button',{name:'Inspect source references'}).click();
    await expect(first.getByRole('heading',{name:'Independent source quotation metadata'})).toBeVisible();
    await first.getByRole('button',{name:/Inspect page/}).first().click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await expect(page.getByText(/No verified PDF is loaded/)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
  });

  test('validates matching PDF bytes and page count before preview',async({page})=>{
    // This fixture packet contains pseudonymous hashes; the unrelated real PDF
    // must not be accepted, even if its pages are valid and renderable.
    await setup(page);
    await page.getByLabel('revised PDF source').setInputFiles(REVISED);
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByText(/revised: not loaded/)).toBeVisible();
  });

  test('exports quote-free quality counters and no human notes',async({page})=>{
    await setup(page);
    const pending=page.waitForEvent('download');
    await page.getByRole('button',{name:'Save quote-free summary'}).click();
    const file=await pending;
    expect(file.suggestedFilename()).toBe('noticebridge-source-quality-summary.json');
    const raw=await readFile(await file.path(),'utf8');
    const value=JSON.parse(raw);
    expect(value.case_count).toBe(5);
    expect(value.open_anomaly_count).toBe(1);
    expect(value.release_approved).toBe(false);
    expect(raw).not.toContain('source_references');
    expect(raw).not.toContain('Inspect this page before deciding');
    expect(raw).not.toContain('case_id');
  });

  test('saves source-bound private assessment with exact quoted hashes, not source text',async({page})=>{
    await setup(page);
    const pending=page.waitForEvent('download');
    await page.getByRole('button',{name:'Save private quality assessment'}).click();
    const file=await pending;
    expect(file.suggestedFilename()).toBe('noticebridge-private-source-quality.json');
    const raw=await readFile(await file.path(),'utf8');
    const value=JSON.parse(raw);
    expect(value.cases).toHaveLength(5);
    expect(value.cases[0].source_quote_fingerprints.length).toBeGreaterThan(0);
    expect(value.all_source_issues_cleared).toBe(false);
    expect(raw).not.toContain('source_references');
  });

  test('can independently verify the exact Python-produced assessment',async({page})=>{
    await setup(page);
    await page.getByLabel('Verify previously exported quality JSON (optional)').setInputFiles(ASSESS);
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByRole('heading',{name:'Evidence quality assessment'})).toBeVisible();
  });

  test('rejects altered computed priorities without hiding the previous valid assessment',async({page})=>{
    await setup(page);
    const value=JSON.parse(await readFile(ASSESS,'utf8'));
    value.priority_counts.blocked=0;
    await page.getByLabel('Verify previously exported quality JSON (optional)').setInputFiles({
      name:'modified-quality.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(value)),
    });
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('heading',{name:'Evidence quality assessment'})).toBeVisible();
  });

  test('coordinator traceability can be used only for the matching PDF pair',async({page})=>{
    await setup(page);
    await page.getByLabel('Coordinator traceability JSON (optional)').setInputFiles(TRACE);
    await expect(page.getByText(/Private traceability present/)).toBeVisible();
    await page.getByRole('button',{name:'Build source inspection queue'}).click();
    await expect(page.locator('.quality-flags').getByText(/Human review is missing or remains unresolved/).first())
      .toBeVisible();
  });

  test('importing corrupt source history never enables a validated queue',async({page})=>{
    await page.goto('/source-quality.html');
    await page.getByLabel('Blinded source packet JSON').setInputFiles(PACKET);
    await page.getByLabel('Human source anomaly ledger JSON').setInputFiles({
      name:'corrupt.json',mimeType:'application/json',buffer:Buffer.from('{"kind":"unknown"}'),
    });
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('button',{name:'Build source inspection queue'})).toBeDisabled();
  });
});
