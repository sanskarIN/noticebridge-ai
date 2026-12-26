import { execFileSync } from 'node:child_process';
import { Buffer } from 'node:buffer';
import { expect, test } from '@playwright/test';

const original = 'Registration closes at 14:20 IST.';
const revised = 'Registration closes at 16:35 IST.';
const condition = 'The registration closing time applies only after the atlas board approves it.';
const makePdf = `
import base64
import json
import sys
import pymupdf

def generate(lines):
    with pymupdf.open() as doc:
        for line in lines:
            page = doc.new_page()
            page.insert_text((72, 72), line)
        return base64.b64encode(doc.tobytes()).decode("ascii")

print(json.dumps([generate([sys.argv[1], sys.argv[3]]), generate([sys.argv[2], sys.argv[3]])]))
`;

test('published closing-time scope appears beside a real two-page PDF citation and not an abstention', async ({ page }) => {
  const files: [string, string] = JSON.parse(execFileSync('python',
    ['-B', '-c', makePdf, original, revised, condition], { encoding: 'utf8' }));
  await page.goto('/');
  for (const [i, role] of (['original', 'revised'] as const).entries()) {
    await page.locator('#' + role).setInputFiles({
      name: `fictional-${role}.pdf`, mimeType: 'application/pdf', buffer: Buffer.from(files[i], 'base64'),
    });
  }
  const compared = page.waitForResponse(response => response.request().method() === 'POST' &&
    new URL(response.url()).pathname === '/api/compare');
  await page.getByRole('button', { name: 'Compare documents' }).click();
  expect((await compared).ok()).toBe(true);
  const input = page.getByRole('textbox', { name: 'Your question', exact: true });
  const ask = page.getByRole('button', { name: 'Ask', exact: true });
  const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
  const latest = log.locator('.chat-exchange').last();
  await input.fill('What is the closing time in the revised notice?');
  await ask.click();

  await expect(latest).toContainText('comparison findings, which may omit conditions printed elsewhere');
  await expect(latest).toContainText('Check the complete notice before relying on a time.');
  await expect(latest).toContainText('No effective cutoff was selected');
  await expect(latest).toContainText(revised);
  await expect(latest).not.toContainText(original);
  await expect(latest).not.toContainText(condition);
  await expect(latest.getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(1);

  await input.fill('What is the revised scholarship closing time?');
  await ask.click();
  await expect(latest.getByRole('heading', { name: 'No supporting finding located' })).toBeVisible();
  await expect(latest).not.toContainText('Check the complete notice before relying on a time.');
  await expect(latest.getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(0);
});
