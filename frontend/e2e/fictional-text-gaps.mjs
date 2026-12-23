import { Buffer } from 'node:buffer';
export const gapFilename = 'fictional-local-notice.pdf';
export const originalText = 'Applications close on March 18, 2026.';
export const replacementText = 'Applications close on April 22, 2026.';
export const question = 'When do applications close?';
export const malformedPdf = () => Buffer.from('%PDF-1.4\nnot a PDF catalog, page tree, or trailer\n');
export function gapPdf(pages) {
  if (!pages.length || pages.length > 3) throw new Error('private fixture limit');
  const stream = body => '<< /Length ' + Buffer.byteLength(body) + ' >>\nstream\n' + body + 'endstream';
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', 'PAGES', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];
  const bitmap = 'q 100 0 0 100 48 600 cm BI /W 2 /H 2 /CS /RGB /BPC 8 /F /AHx ID ff000000ff000000ffffffff> EI Q\n';
  const refs = [];
  for (const item of pages) {
    if (item !== 'blank' && item !== 'bitmap' && !/^Applications close on [A-Za-z]+ [0-9]+, 2026\.$/u.test(item)) throw new Error('unsupported fixture data');
    const page = objects.length + 1;
    refs.push(page + ' 0 R');
    objects.push('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ' + (page + 1) + ' 0 R >>');
    objects.push(stream(item === 'blank' ? '' : item === 'bitmap' ? bitmap : 'BT /F1 12 Tf 48 740 Td (' + item + ') Tj ET\n'));
  }
  objects[1] = '<< /Type /Pages /Kids [' + refs.join(' ') + '] /Count ' + refs.length + ' >>';
  let bytes = '%PDF-1.4\n';
  const offsets = [];
  for (const [index, object] of objects.entries()) {
    offsets.push(Buffer.byteLength(bytes));
    bytes += (index + 1) + ' 0 obj\n' + object + '\nendobj\n';
  }
  const start = Buffer.byteLength(bytes);
  return Buffer.from(bytes + 'xref\n0 ' + (offsets.length + 1) + '\n0000000000 65535 f \n' +
    offsets.map(offset => String(offset).padStart(10, '0') + ' 00000 n \n').join('') +
    'trailer\n<< /Size ' + (offsets.length + 1) + ' /Root 1 0 R >>\nstartxref\n' + start + '\n%%EOF\n');
}
