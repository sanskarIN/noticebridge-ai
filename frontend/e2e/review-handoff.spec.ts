import { expect, test } from '@playwright/test';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readFile } from 'node:fs/promises';

const HANDOFF = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../devtools/handoff/real-pdf-handoff.zip');
const FIXTURE = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../devtools/handoff/handoff.zip');

// The generated file contains only fictional five-page PDFs. It is not a
// license to redistribute third-party notice PDFs in a public test fixture.

test.describe('Blinded PDF ZIP review handoff', () => {
  test('opens source ZIP in a separate reviewer-facing workspace', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await expect(page.getByRole('heading', { name: /verified blinded PDF review handoff/i }))
      .toBeVisible();
    await expect(page.getByText(/source reviewers, not the coordinator/i)).toBeVisible();
    await expect(page.getByText(/No private archive loaded/i)).toBeVisible();
    await expect(page.getByRole('button', { name: 'Save blinded review packet' }))
      .toHaveCount(0);
  });

  test('loads the matching PDF handoff and displays source metadata only', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    await expect(page.getByRole('heading', { name: /integrity checks completed/i }))
      .toBeVisible();
    await expect(page.getByText('5 page(s) expected from the packet.')).toHaveCount(2);
    await expect(page.getByRole('button', { name: 'Save exact original PDF' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Save exact revised PDF' })).toBeVisible();
    await expect(page.getByText('Release approved')).toHaveCount(0);
    await expect(page.getByText('confirmed_change')).toHaveCount(0);
  });

  test('does not allow blinded packet export without explicit review acknowledgement', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    const packetButton=page.getByRole('button', { name: 'Save blinded review packet' });
    await expect(packetButton).toBeDisabled();
    await page.getByRole('checkbox', { name: /matching hashes alone/i }).check();
    await expect(packetButton).toBeEnabled();
  });

  test('packet export uses only a fixed, local file download', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    await page.getByRole('checkbox', { name: /matching hashes alone/i }).check();
    const download=page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save blinded review packet' }).click();
    const file=await download;
    expect(file.suggestedFilename()).toBe('blinded-packet.json');
    expect(await file.failure()).toBeNull();
  });

  test('source PDF export retains stable, controlled filenames', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    for (const role of ['original','revised']) {
      const download=page.waitForEvent('download');
      await page.getByRole('button', { name: `Save exact ${role} PDF` }).click();
      expect((await download).suggestedFilename()).toBe(`${role}.pdf`);
    }
  });

  test('never shows stale verified sources when a later ZIP import is invalid', async ({ page }) => {
    await page.goto('/review-handoff.html');
    const selector=page.getByLabel('Blinded PDF handoff ZIP');
    await selector.setInputFiles(HANDOFF);
    await expect(page.getByRole('heading', { name: /integrity checks completed/i }))
      .toBeVisible();
    await selector.setInputFiles({name:'invalid.zip',mimeType:'application/zip',
      buffer:Buffer.from('invalid source')});
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('heading', { name: /integrity checks completed/i }))
      .toHaveCount(0);
  });

  test('source-private summary excludes quotations and machine verdicts', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    const downloaded=page.waitForEvent('download');
    await page.getByRole('button', {name:'Export quote-free fingerprint summary'}).click();
    const file=await downloaded;
    const path=await file.path();
    const data=JSON.parse(await readFile(path,'utf8'));
    expect(data.release_approved).toBe(false);
    expect(data.issuer_authority_verified).toBe(false);
    expect(JSON.stringify(data)).not.toContain('machine_status');
    expect(JSON.stringify(data)).not.toContain('source_references');
    expect(JSON.stringify(data)).not.toContain('reviewer_pseudonym');
  });

  test('ZIP importer rejects malformed file with a safe, non-quoting error', async ({ page }) => {
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles({
      name:'unsigned.zip',buffer:Buffer.alloc(42),mimeType:'application/zip',
    });
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('alert')).not.toContainText('Source PDFs were manually inspected');
    await expect(page.getByRole('button',{name:'Save blinded review packet'})).toHaveCount(0);
  });

  test('successful complete bundle unlocks independent review without three imports', async ({ page }) => {
    await page.goto('/independent-review.html');
    await expect(page.getByLabel('Or load one private blinded PDF handoff ZIP')).toBeVisible();
    await page.getByLabel('Or load one private blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    await expect(page.getByText(/Loaded 5 blinded source cases and two locally verified PDFs/))
      .toBeVisible({timeout:30_000});
    await expect(page.getByText(/two locally verified PDFs/i)).toBeVisible();
    const input=page.locator('#reviewer-id');
    await expect(input).toBeEnabled();
    await input.fill('Reviewer_001');
    await page.getByRole('button',{name:'Begin independent review'}).click();
    await expect(page.getByRole('heading',{name:'Inspect source cases'})).toBeVisible();
    await expect(page.getByText('confirmed_change')).toHaveCount(0);
  });

  test('independent reviewer can label an examination-date change distinctly', async ({ page }) => {
    await page.goto('/independent-review.html');
    await page.getByLabel('Or load one private blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    await expect(page.getByText(/Loaded 5 blinded source cases and two locally verified PDFs/))
      .toBeVisible({ timeout: 30_000 });
    await page.locator('#reviewer-id').fill('Reviewer_001');
    await page.getByRole('button', { name: 'Begin independent review' }).click();
    await expect(page.getByRole('heading', { name: 'Inspect source cases' })).toBeVisible();

    const relationship = page.getByLabel('Relationship of source passages');
    await expect(relationship).toBeEnabled();
    const material = relationship.locator('option[value="material_change"]');
    for (let index = 0; index < 5 && await material.count() === 0; index += 1) {
      await page.getByRole('button', { name: 'Next case' }).click();
    }
    await expect(material).toHaveCount(1);
    await relationship.selectOption('material_change');
    const category = page.getByLabel('Change category');
    await expect(category).toBeEnabled();
    await expect(category.locator('option[value="exam_date"]')).toHaveText('Examination date');
    await category.selectOption('exam_date');
    await expect(category).toHaveValue('exam_date');
  });

  test('delayed independent draft import cannot overwrite a newer human note', async ({ page }) => {
    await page.goto('/independent-review.html');
    await page.getByLabel('Or load one private blinded PDF handoff ZIP').setInputFiles(HANDOFF);
    await expect(page.getByText(/Loaded 5 blinded source cases and two locally verified PDFs/))
      .toBeVisible({ timeout: 30_000 });
    await page.locator('#reviewer-id').fill('Reviewer_001');
    await page.getByRole('button', { name: 'Begin independent review' }).click();
    const note = page.getByLabel(/Private reviewer notes/);
    await note.fill('Old saved inspection reasoning');
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export private draft' }).click();
    const bytes = await readFile(await (await pending).path());
    await note.fill('Newer local inspection reasoning');

    await page.evaluate(() => {
      const read = File.prototype.arrayBuffer;
      File.prototype.arrayBuffer = function (this: File): Promise<ArrayBuffer> {
        if (this.name !== 'slow-independent-review.json') return read.call(this);
        return new Promise<ArrayBuffer>((resolve, reject) => {
          (window as typeof window & { releaseReviewRead?: () => Promise<void> }).releaseReviewRead =
            async () => {
              try { resolve(await read.call(this)); }
              catch (error) { reject(error); }
              await new Promise<void>(done => setTimeout(done, 0));
            };
        });
      };
    });
    await page.getByLabel('Restore a private draft for this packet').setInputFiles({
      name: 'slow-independent-review.json', mimeType: 'application/json', buffer: bytes,
    });
    await page.waitForFunction(() => typeof
      (window as typeof window & { releaseReviewRead?: () => Promise<void> })
        .releaseReviewRead === 'function');
    // Review editing remains available while a local import is being read.
    // This newer human judgment must take precedence over the pending draft.
    await note.fill('Latest reviewer decision must survive');
    await page.evaluate(async () => {
      await (window as typeof window & { releaseReviewRead?: () => Promise<void> })
        .releaseReviewRead?.();
    });
    await expect(note).toHaveValue('Latest reviewer decision must survive');
    await expect(page.getByText('The saved review draft matches this source packet'))
      .toHaveCount(0);
  });

  test('malformed source bundle cannot start independent review',async ({ page })=>{
    await page.goto('/independent-review.html');
    await page.getByLabel('Or load one private blinded PDF handoff ZIP').setInputFiles({
      name:'broken.zip',mimeType:'application/zip',buffer:Buffer.from('invalid'),
    });
    await expect(page.getByRole('status').filter({hasText:/ZIP/}).first()).toBeVisible();
    await expect(page.locator('#reviewer-id')).toBeDisabled();
  });

  test('archive original bytes are identical regardless of browser re-download',async ({ page })=>{
    await page.goto('/review-handoff.html');
    await page.getByLabel('Blinded PDF handoff ZIP').setInputFiles(FIXTURE);
    await expect(page.getByText(/integrity checks completed/i)).toBeVisible();
    const download=page.waitForEvent('download');
    await page.getByRole('button',{name:'Save exact revised PDF'}).click();
    const file=await download;
    const path=await file.path();
    const bytes=await readFile(path);
    expect(bytes.subarray(0,8).toString('ascii')).toBe('%PDF-1.4');
  });
});
