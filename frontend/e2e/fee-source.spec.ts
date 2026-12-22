import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { feeCases, feePdf } from './fee-source-fixtures.mjs';

for (const fixture of feeCases) {
  test(`live fictional PDFs: ${fixture.id}`, async ({ page }) => {
    await page.goto('/?view=compare');
    for (const role of ['original', 'revised'] as const) {
      await page.locator(`#${role}`).setInputFiles({
        name: `${fixture.id}-${role}.pdf`, mimeType: 'application/pdf', buffer: feePdf(fixture, role),
      });
    }
    const response = page.waitForResponse(result => result.url().endsWith('/api/compare') &&
      result.request().method() === 'POST');
    await page.getByRole('button', { name: /Compare documents/ }).click();
    expect((await response).ok()).toBe(true);
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    const input = page.getByLabel('Question about printed PDF text');
    await expect(input).toBeVisible();
    const requests: string[] = [];
    page.on('request', request => { if (/\/api\//u.test(request.url())) requests.push(request.url()); });
    await input.fill(fixture.question);
    await page.getByRole('button', { name: 'Search text' }).click();
    const log = page.getByRole('log', { name: 'Local PDF text questions' });
    await expect(log).toContainText(fixture.question);

    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export text Q&A (JSON)' }).click();
    const { exchanges } = JSON.parse(await readFile(await (await pending).path(), 'utf8'));
    const [{ answer }] = exchanges;
    const roles = ['original', 'revised'] as const;
    for (const role of roles) {
      const citations = answer.citations.filter((citation: { role: string }) => citation.role === role);
      expect(citations.map((citation: { text: string }) => citation.text)).toEqual(fixture.matches[role]);
      for (const citation of citations) {
        expect(citation.filename).toBe(`${fixture.id}-${role}.pdf`);
        expect(citation.page).toBe(1);
        await expect(log).toContainText(citation.text);
      }
    }
    const matched = roles.filter(role => fixture.matches[role].length > 0).length;
    expect(answer.status).toBe(['not_found', 'incomplete', 'sources_found'][matched]);
    if (matched === 2) await expect(log).toContainText('do not establish which amount applies');
    expect(requests).toEqual([]);
  });
}
