import { expect, test } from '@playwright/test';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readFile } from 'node:fs/promises';

const FIXTURE_ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../devtools/corrections');
const PACKET = resolve(FIXTURE_ROOT, 'real-packet.json');
const ORIGINAL = resolve(FIXTURE_ROOT, 'real-original.pdf');
const REVISED = resolve(FIXTURE_ROOT, 'real-revised.pdf');

async function openPacket(page: import('@playwright/test').Page) {
  await page.goto('/source-corrections.html');
  await page.getByLabel('1. Blinded source packet').setInputFiles(PACKET);
  await expect(page.getByRole('heading', { name: /flag one exact PDF source quotation/i }))
    .toBeVisible();
}

async function createIssue(page: import('@playwright/test').Page, note = 'Review page context carefully') {
  await page.getByLabel('Manual source-review note (private)').fill(note);
  await page.getByRole('button', { name: 'Record source anomaly' }).click();
  await expect(page.getByText('source-issue-000001')).toBeVisible();
}

test.describe('Private source correction workbench', () => {
  test('starts without a source report or official authority claims', async ({ page }) => {
    await page.goto('/source-corrections.html');
    await expect(page.getByRole('heading', { name: /flag source evidence for manual correction/i }))
      .toBeVisible();
    await expect(page.getByText(/No private source review packet loaded/)).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Recorded source anomalies' })).toHaveCount(0);
    await expect(page.getByLabel('2. Restore a previous anomaly ledger (optional)')).toBeDisabled();
    await expect(page.getByText(/does not verify reviewer identity/i)).toBeVisible();
  });

  test('loads a blinded packet, lists source cases and exact page references', async ({ page }) => {
    await openPacket(page);
    await expect(page.getByText(/5 source cases/)).toBeVisible();
    await expect(page.getByText(/original PDF not verified/)).toBeVisible();
    await expect(page.getByLabel('Source case')).toBeEnabled();
    await expect(page.getByLabel('Quoted source')).toBeEnabled();
    await expect(page.locator('blockquote').first()).toBeVisible();
  });

  test('source PDF preview traps keyboard focus and returns to its opener', async ({ page }) => {
    await openPacket(page);
    const opener = page.getByRole('button', { name: 'Open exact source PDF page' }).first();
    await opener.focus();
    await opener.click();
    const dialog = page.getByRole('dialog');
    const close = dialog.getByRole('button', { name: 'Close page preview (Esc)' });
    await expect(dialog).toHaveAttribute('aria-modal', 'true');
    await expect(close).toBeFocused();
    // With no source PDF uploaded, the dialog has only one focusable button.
    // Tab must not move focus to uploads or review controls behind the overlay.
    await page.keyboard.press('Tab');
    await expect(close).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(close).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(opener).toBeFocused();
  });

  test('rejects a damaged blinded packet without revealing source text in errors', async ({ page }) => {
    await page.goto('/source-corrections.html');
    await page.getByLabel('1. Blinded source packet').setInputFiles({
      name: 'invalid.json', mimeType: 'application/json', buffer: Buffer.from('{"cases":[]}'),
    });
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('heading', { name: /flag one exact PDF source quotation/i }))
      .toHaveCount(0);
  });

  test('flags a source anomaly without modifying the original PDF', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    await expect(page.getByText('1 matching anomaly records')).toBeVisible();
    await page.locator('.correction-history summary').first().click();
    await expect(page.getByText('Review page context carefully')).toBeVisible();
    const originalBytes = await readFile(ORIGINAL);
    expect(originalBytes.subarray(0, 5).toString('ascii')).toBe('%PDF-');
  });

  test('must not close an anomaly without verifying a source PDF', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('The PDF source needs page inspection');
    await expect(page.getByText(/Load and verify the matching source PDF before closing/))
      .toBeVisible();
    await expect(page.getByRole('button', { name: 'Record manual closure' })).toBeDisabled();
  });

  test('supports source-linked closure only after manual attestation', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    // The first synthetic case cites revised page 3, so source attestation
    // must be enabled only by that exact role's verified PDF.
    await page.getByLabel('Updated notice PDF (hash and page count checked)')
      .setInputFiles(REVISED);
    await expect(page.getByText(/revised PDF verified/)).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('I checked the matching source page');
    const close = page.getByRole('button', { name: 'Record manual closure' });
    await expect(close).toBeDisabled();
    await page.getByRole('checkbox', { name: /I personally inspected the matching source PDF page/ })
      .check();
    await expect(close).toBeEnabled();
    await close.click();
    await expect(page.getByText(/Recorded as closed/)).toBeVisible();
    await expect(page.getByText(/This is not an official source verification/)).toBeVisible();
  });

  test('can reopen a previously closed anomaly with an explanation', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    await page.getByLabel('Updated notice PDF (hash and page count checked)').setInputFiles(REVISED);
    await expect(page.getByText(/revised PDF verified/)).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('Inspected the PDF page manually');
    await expect(page.getByRole('checkbox', { name: /I personally inspected/ })).toBeEnabled();
    await page.getByRole('checkbox', { name: /I personally inspected/ }).check();
    await page.getByRole('button', { name: 'Record manual closure' }).click();
    // Check the visible issue badge, not the hidden <option> in the status filter.
    const issueStatus = page.locator('.correction-issue .correction-status');
    await expect(issueStatus).toBeVisible();
    await expect(issueStatus).toHaveText('Recorded as closed');
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('Additional source context requires review');
    await page.getByRole('button', { name: 'Reopen for inspection' }).click();
    await expect(issueStatus).toBeVisible();
    await expect(issueStatus).toHaveText('Needs review');
    await expect(page.locator('.correction-history summary')).toHaveText('3 private inspection note(s)');

    // Reopening must restore review-required counters without asserting issuer authority.
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save quote-free count summary' }).click();
    const summary = JSON.parse(await readFile(await (await pending).path(), 'utf8'));
    expect(summary.open_anomalies).toBe(1);
    expect(summary.closed_anomalies).toBe(0);
    expect(summary.event_count).toBe(3);
    expect(summary.issuer_authority_verified).toBe(false);
    expect(JSON.stringify(summary)).not.toContain('Additional source context requires review');
  });

  test('source PDF fingerprint mismatch remains unavailable for inspection', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    await page.getByLabel('Original notice PDF (hash and page count checked)')
      .setInputFiles(REVISED);
    await expect(page.getByRole('alert')).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('Cannot verify swapped PDF source');
    await expect(page.getByRole('button', { name: 'Record manual closure' })).toBeDisabled();
  });

  test('replacing a verified PDF revokes its prior manual inspection', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    const updatedPdf = page.getByLabel('Updated notice PDF (hash and page count checked)');
    await updatedPdf.setInputFiles(REVISED);
    await expect(page.getByText(/revised PDF verified/)).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('First source inspection');
    const inspected = page.getByRole('checkbox', {
      name: /I personally inspected the matching source PDF page/,
    });
    await inspected.check();
    await expect(page.getByRole('button', { name: 'Record manual closure' })).toBeEnabled();

    // The replacement has the wrong source hash. Previously verified bytes
    // and previously checked human-attestation state must not survive it.
    await updatedPdf.setInputFiles(ORIGINAL);
    await expect(page.getByText(/revised PDF not verified/)).toBeVisible();
    await expect(page.getByRole('alert')).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true }).fill('Needs reinspection');
    await expect(inspected).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Record manual closure' })).toBeDisabled();

    // Even when the correct file is selected again, manually checking a
    // source page is a fresh human action, never a retained checkbox.
    await updatedPdf.setInputFiles(REVISED);
    await expect(page.getByText(/revised PDF verified/)).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await expect(inspected).not.toBeChecked();
    await expect(page.getByRole('button', { name: 'Record manual closure' })).toBeDisabled();
    await expect(page.getByText('1 matching anomaly records')).toBeVisible();
  });

  test('exports a quote-free summary with no private notes', async ({ page }) => {
    await openPacket(page);
    await createIssue(page, 'Private unusual phrase in source note');
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save quote-free count summary' }).click();
    const file = await pending;
    expect(file.suggestedFilename()).toBe('noticebridge-source-correction-summary.json');
    const contents = JSON.parse(await readFile(await file.path(), 'utf8'));
    expect(contents.open_anomalies).toBe(1);
    expect(contents.source_pdf_modified).toBe(false);
    expect(contents.release_approved).toBe(false);
    expect(JSON.stringify(contents)).not.toContain('Private unusual phrase');
    expect(JSON.stringify(contents)).not.toContain('source_references');
  });

  test('replacing the source packet clears prior notes and PDF attestations', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    await page.getByLabel('Updated notice PDF (hash and page count checked)')
      .setInputFiles(REVISED);
    await expect(page.getByText(/revised PDF verified/)).toBeVisible();

    // The same bytes still represent a new review session. Neither historical
    // notes nor prior local-file verification may carry into the new session.
    await page.getByLabel('1. Blinded source packet').setInputFiles(PACKET);
    await expect(page.getByText(/revised PDF not verified/)).toBeVisible();
    await expect(page.getByText('0 matching anomaly records')).toBeVisible();
    await expect(page.getByText('source-issue-000001')).toHaveCount(0);

    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save private anomaly ledger' }).click();
    const ledger = JSON.parse(await readFile(await (await pending).path(), 'utf8'));
    expect(ledger.events).toEqual([]);
    expect(ledger.source_authority_verified).toBe(false);
    expect(ledger.release_approved).toBe(false);
  });

  test('opening the same packet clears unsaved form choices and stale file errors', async ({ page }) => {
    await openPacket(page);
    const note = page.getByLabel('Manual source-review note (private)');
    await note.fill('Unsaved review note must never transfer to the next session');
    await page.getByLabel('Issue category').selectOption('incorrect_source_page');
    await page.getByLabel('Find source issue').fill('private search query');
    await page.getByLabel('Review status').selectOption('closed');
    await page.getByLabel('Original notice PDF (hash and page count checked)')
      .setInputFiles(REVISED);
    await expect(page.getByRole('alert')).toBeVisible();

    // Re-importing identical bytes starts a new private review context.
    await page.getByLabel('1. Blinded source packet').setInputFiles(PACKET);
    await expect(note).toHaveValue('');
    await expect(page.getByLabel('Issue category')).toHaveValue('missing_surrounding_context');
    await expect(page.getByLabel('Find source issue')).toHaveValue('');
    await expect(page.getByLabel('Review status')).toHaveValue('all');
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByText('0 matching anomaly records')).toBeVisible();
  });

  test('restoring a ledger clears uncommitted notes and prior manual attestation', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save private anomaly ledger' }).click();
    const bytes = await readFile(await (await pending).path());

    await page.getByLabel('Updated notice PDF (hash and page count checked)')
      .setInputFiles(REVISED);
    await expect(page.getByText(/revised PDF verified/)).toBeVisible();
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await page.getByLabel('Review note', { exact: true })
      .fill('Unsubmitted note from before ledger restore');
    const attestation = page.getByRole('checkbox', {
      name: /I personally inspected the matching source PDF page/,
    });
    await attestation.check();
    await expect(attestation).toBeChecked();
    await page.getByLabel('Find source issue').fill('source-issue-000001');

    // A restored ledger may contain the same issue ID, but React must not reuse
    // any uncommitted text, review filters or user attestation from the old UI.
    await page.getByLabel('2. Restore a previous anomaly ledger (optional)')
      .setInputFiles({
        name: 'saved-anomaly-ledger.json', mimeType: 'application/json', buffer: bytes,
      });
    await expect(page.getByText('1 matching anomaly records')).toBeVisible();
    await expect(page.getByLabel('Find source issue')).toHaveValue('');
    await expect(page.getByLabel('Review note', { exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Add manual follow-up' }).click();
    await expect(page.getByLabel('Review note', { exact: true })).toHaveValue('');
    await expect(page.getByRole('checkbox', {
      name: /I personally inspected the matching source PDF page/,
    })).not.toBeChecked();
    await expect(page.getByRole('button', { name: 'Record manual closure' })).toBeDisabled();
  });

  test('a delayed PDF verification cannot overwrite a replaced packet session', async ({ page }) => {
    // Hold exactly one local PDF read at its asynchronous trust boundary.
    // Replacing the packet while that read is suspended must win permanently.
    await page.addInitScript(() => {
      const read = File.prototype.arrayBuffer;
      File.prototype.arrayBuffer = function (this: File): Promise<ArrayBuffer> {
        if (this.name !== 'real-revised.pdf') return read.call(this);
        return new Promise<ArrayBuffer>((resolve, reject) => {
          (window as typeof window & { releaseSourceRead?: () => void }).releaseSourceRead =
            () => { read.call(this).then(resolve, reject); };
        });
      };
    });
    await openPacket(page);
    await page.getByLabel('Updated notice PDF (hash and page count checked)')
      .setInputFiles(REVISED);
    await expect(page.getByText('Checking local source file…')).toBeVisible();
    await page.waitForFunction(() =>
      typeof (window as typeof window & { releaseSourceRead?: () => void })
        .releaseSourceRead === 'function');
    await page.getByLabel('1. Blinded source packet').setInputFiles(PACKET);
    await expect(page.getByText(/revised PDF not verified/)).toBeVisible();

    await page.evaluate(() => {
      (window as typeof window & { releaseSourceRead?: () => void }).releaseSourceRead?.();
    });
    await expect(page.getByText('Checking local source file…')).toHaveCount(0);
    await expect(page.getByText(/revised PDF not verified/)).toBeVisible();
    await expect(page.getByText(/revised PDF verified/)).toHaveCount(0);
    await expect(page.getByText('0 matching anomaly records')).toBeVisible();
  });

  test('can save and restore exact event history in the same source pair', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save private anomaly ledger' }).click();
    const download = await pending;
    expect(download.suggestedFilename()).toBe('noticebridge-source-corrections.json');
    const bytes = await readFile(await download.path());
    const saved = JSON.parse(bytes.toString('utf8'));
    expect(saved.events).toHaveLength(1);
    expect(saved.release_approved).toBe(false);
    await page.reload();
    await page.getByLabel('1. Blinded source packet').setInputFiles(PACKET);
    await page.getByLabel('2. Restore a previous anomaly ledger (optional)').setInputFiles({
      name: 'private.json', mimeType: 'application/json', buffer: bytes,
    });
    await expect(page.getByText('source-issue-000001')).toBeVisible();
    await expect(page.getByText('1 matching anomaly records')).toBeVisible();
  });

  test('a delayed ledger restore blocks concurrent source-issue writes', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save private anomaly ledger' }).click();
    const bytes = await readFile(await (await pending).path());
    await page.getByLabel('Manual source-review note (private)')
      .fill('A second inspection note must not race with the import');
    const create = page.getByRole('button', { name: 'Record source anomaly' });
    await expect(create).toBeEnabled();

    // Suspend the local JSON file read; no remote calls or arbitrary sleeps.
    await page.evaluate(() => {
      const read = File.prototype.arrayBuffer;
      File.prototype.arrayBuffer = function (this: File): Promise<ArrayBuffer> {
        if (this.name !== 'slow-private-ledger.json') return read.call(this);
        return new Promise<ArrayBuffer>((resolve, reject) => {
          (window as typeof window & { releaseLedgerRead?: () => void }).releaseLedgerRead =
            () => { read.call(this).then(resolve, reject); };
        });
      };
    });
    await page.getByLabel('2. Restore a previous anomaly ledger (optional)')
      .setInputFiles({ name: 'slow-private-ledger.json', mimeType: 'application/json', buffer: bytes });
    await page.waitForFunction(() =>
      typeof (window as typeof window & { releaseLedgerRead?: () => void })
        .releaseLedgerRead === 'function');
    await expect(create).toBeDisabled();

    await page.evaluate(() => {
      (window as typeof window & { releaseLedgerRead?: () => void }).releaseLedgerRead?.();
    });
    await expect(page.getByText('Checking local source file…')).toHaveCount(0);
    // The imported ledger retains its committed history, but deliberately
    // discards the old form's unsubmitted note and manual-review state.
    await expect(page.getByLabel('Manual source-review note (private)')).toHaveValue('');
    const restoredSubmit = page.locator('.correction-add button[type="submit"]');
    await expect(restoredSubmit).toHaveCount(1);
    await expect(restoredSubmit).toBeDisabled();
    await expect(page.getByText('1 matching anomaly records')).toBeVisible();
    await expect(page.getByText('source-issue-000001')).toBeVisible();
  });

  test('tampered ledger import is rejected and current state survives', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save private anomaly ledger' }).click();
    const saved = JSON.parse((await readFile(await (await pending).path())).toString());
    saved.events[0].data.note = 'Tampered entry';
    await page.getByLabel('2. Restore a previous anomaly ledger (optional)').setInputFiles({
      name: 'tampered.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(saved)),
    });
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByText('source-issue-000001')).toBeVisible();
  });

  test('filters anomalies without changing the underlying event history', async ({ page }) => {
    await openPacket(page);
    await createIssue(page);
    await page.getByLabel('Review status').selectOption('closed');
    await expect(page.getByText('0 matching anomaly records')).toBeVisible();
    await page.getByLabel('Review status').selectOption('open');
    await expect(page.getByText('1 matching anomaly records')).toBeVisible();
    await page.getByLabel('Find source issue').fill('absent-case');
    await expect(page.getByText('0 matching anomaly records')).toBeVisible();
  });
});
