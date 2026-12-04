/** SHA-256 source binding and offline import verification for reviewer work. */
import type { DocumentFile, PacketSession, ReviewPacket, Role } from './types.ts';
import { MAX_PACKET_FILE_BYTES, MAX_PDF_FILE_BYTES, ROLES } from './types.ts';
import { loadJsonFile, sha256, unframeCanonicalJson } from './json.ts';
import { validateReviewPacket } from './validate.ts';

export type OpenPdf = (bytes: Uint8Array) => Promise<{
  numPages: number;
  destroy: () => Promise<void> | void;
}>;

export class ReviewSourceError extends Error {
  constructor(message: string) { super(message); this.name = 'ReviewSourceError'; }
}

function require(condition: unknown, message: string): asserts condition {
  if (!condition) throw new ReviewSourceError(message);
}

/**
 * The private CLI exports the Python canonical packet followed by one newline.
 * Its SHA-256 uses the canonical bytes *without* the newline. Do not
 * reserialize floats and Unicode through JSON.stringify: that would silently
 * change JSON number spelling and therefore the packet fingerprint.
 */
export async function loadReviewPacket(file: File): Promise<PacketSession> {
  const { raw, value } = await loadJsonFile(file, MAX_PACKET_FILE_BYTES);
  const packet = validateReviewPacket(value);
  const packetSha256 = await sha256(unframeCanonicalJson(raw));
  await verifyQuoteFingerprints(packet);
  return { packet, packetSha256, source: 'imported_packet', canonicalBytes: raw.byteLength };
}

export async function verifyQuoteFingerprints(packet: ReviewPacket): Promise<void> {
  let checked = 0;
  for (const item of packet.cases) {
    for (const quote of item.source_references) {
      // Quote hashes are validation aids only; matching extracted words do
      // not imply that the issuer, document signature or policy is authentic.
      const bytes = new TextEncoder().encode(quote.quote);
      const calculated = await sha256(bytes);
      require(calculated === quote.quote_sha256, 'PDF source quotation fingerprint differs');
      checked += 1;
      require(checked <= 16000, 'Too many PDF quotations to verify');
    }
  }
}

/** Sanity-check PDF header without treating the header as security validation. */
function pdfHeader(bytes: Uint8Array): boolean {
  if (!bytes.length) return false;
  // PDF 1.7 permits a few prefix bytes; PyMuPDF is strict about content but
  // it may accept a BOM or whitespace at the start. The reviewer reads only
  // local already-hashed files, and the PDF.js parser is the final validator.
  const prefix = new TextDecoder('latin1').decode(bytes.subarray(0, 1024));
  return prefix.includes('%PDF-');
}

export async function verifySourceFile(
  session: PacketSession, role: Role, file: File, openPdf: OpenPdf,
): Promise<DocumentFile> {
  require(ROLES.includes(role), 'Unknown PDF source role');
  require(file.size > 0 && file.size <= MAX_PDF_FILE_BYTES,
    'Source PDF must be nonempty and at most 10 MiB');
  const bytes = new Uint8Array(await file.arrayBuffer());
  require(bytes.length > 0 && bytes.length <= MAX_PDF_FILE_BYTES,
    'Source file changed while it was being read');
  require(pdfHeader(bytes), 'Selected source is not recognized as a PDF');
  const fingerprint = await sha256(bytes);
  require(fingerprint === session.packet.source_fingerprints[role],
    `The selected ${role} PDF does not match the packet fingerprint`);
  let pdf: Awaited<ReturnType<OpenPdf>> | null = null;
  try {
    // PDF parsing occurs only on the user's local browser computer. A
    // sandboxed browser is not a substitute for source-authenticity checks.
    pdf = await openPdf(bytes);
    require(Number.isInteger(pdf.numPages) &&
      pdf.numPages === session.packet.source_roles[role].page_count,
      `The ${role} PDF page count differs from the packet`);
  } catch (error) {
    if (error instanceof ReviewSourceError) throw error;
    throw new ReviewSourceError(`The ${role} PDF cannot be inspected locally`);
  } finally {
    await pdf?.destroy();
  }
  return { role, file, sha256: fingerprint, pageCountVerified: true };
}

export function verifySourceSet(session: PacketSession,
  sources: Partial<Record<Role, DocumentFile>>): boolean {
  return ROLES.every(role => {
    const source = sources[role];
    return !!source && source.sha256 === session.packet.source_fingerprints[role] &&
      source.role === role && source.pageCountVerified;
  });
}

export function sourceFileSummary(session: PacketSession,
  sources: Partial<Record<Role, DocumentFile>>): string[] {
  return ROLES.map(role => {
    const source = sources[role];
    if (!source) return `${role}: source PDF not selected or verified`;
    if (source.sha256 !== session.packet.source_fingerprints[role]) {
      return `${role}: source fingerprint differs`;
    }
    if (!source.pageCountVerified) return `${role}: page count not verified`;
    return `${role}: source bytes and page count match the packet`;
  });
}
