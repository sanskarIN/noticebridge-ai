// Developer-visible fictional fixture; the same filename intentionally represents two different PDFs.
import { Buffer } from 'node:buffer';

export const filename = 'fictional-park-permit.pdf';
export const inquiry = 'When do applications close?';
export const original = ['Applications close on March 18, 2026.', 'Applications close on March 26, 2026.'];
export const replacement = ['Applications close on April 14, 2026.', 'Applications close on April 22, 2026.'];

export function citationPdf(lines) {
  if (lines.length !== 2 || !lines.every(line => /^[A-Za-z0-9 ,.:]+$/u.test(line))) throw new Error('Expected two ASCII fixture lines');
  const streams = lines.map((line, i) => ('BT /F1 12 Tf 48 742 Td (Fictional Park Permit - Page ' + (i + 1) +
    ') Tj ET\nBT /F1 12 Tf 48 714 Td (' + line + ') Tj ET\n'));
  const page = content => '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents ' + content + ' 0 R >>';
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>',
    page(6), page(7), '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    ...streams.map(stream => '<< /Length ' + Buffer.byteLength(stream) + ' >>\nstream\n' + stream + 'endstream')];
  let pdf = '%PDF-1.4\n';
  const offsets = [];
  for (const [i, obj] of objects.entries()) {
    offsets.push(Buffer.byteLength(pdf));
    pdf += (i + 1) + ' 0 obj\n' + obj + '\nendobj\n';
  }
  const start = Buffer.byteLength(pdf);
  return Buffer.from(pdf + 'xref\n0 8\n0000000000 65535 f \n' +
    offsets.map(offset => String(offset).padStart(10, '0') + ' 00000 n \n').join('') +
    'trailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n' + start + '\n%%EOF\n');
}
