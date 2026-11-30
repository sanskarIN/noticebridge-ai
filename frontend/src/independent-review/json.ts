/**
 * Bounded JSON reader rejecting ambiguous duplicate object keys.
 *
 * JSON.parse silently accepts duplicate fields, which would leave the hash
 * representation of a reviewer packet ambiguous. This scanner validates the
 * grammar and detects duplicates *before* JSON.parse gets the decoded object.
 * It never uses eval, dynamic code, remote resources, or HTML interpolation.
 */
const MAX_JSON_DEPTH = 32;
const MAX_JSON_MEMBERS = 80_000;
const MAX_STRING_CHARS = 8192;

export class ReviewJsonError extends Error {
  constructor(message: string) { super(message); this.name = 'ReviewJsonError'; }
}

export class JsonScanner {
  private readonly content: string;
  private cursor = 0;
  private members = 0;
  constructor(content: string) { this.content = content; }

  private fail(): never {
    throw new ReviewJsonError('Invalid or ambiguous review JSON');
  }

  private peek(): string { return this.content[this.cursor] ?? ''; }
  private take(): string {
    const char = this.peek();
    if (!char) this.fail();
    this.cursor += 1;
    return char;
  }
  private whitespace(): void {
    while (/\s/u.test(this.peek()) && this.peek()) this.cursor += 1;
  }
  private member(): void {
    this.members += 1;
    if (this.members > MAX_JSON_MEMBERS) {
      throw new ReviewJsonError('Review JSON exceeds the element budget');
    }
  }
  private expect(char: string): void {
    if (this.take() !== char) this.fail();
  }

  private string(): string {
    this.expect('"');
    let decoded = '';
    let textLength = 0;
    while (true) {
      const char = this.take();
      if (char === '"') return decoded;
      if (char === '\\') {
        const escaped = this.take();
        if (escaped === 'u') {
          let digits = '';
          for (let i = 0; i < 4; i += 1) digits += this.take();
          if (!/^[a-fA-F0-9]{4}$/u.test(digits)) this.fail();
          decoded += String.fromCharCode(parseInt(digits, 16));
        } else {
          const values: Record<string, string> = {
            '"': '"', '\\': '\\', '/': '/', b: '\b', f: '\f',
            n: '\n', r: '\r', t: '\t',
          };
          if (!(escaped in values)) this.fail();
          decoded += values[escaped];
        }
      } else {
        if (char.charCodeAt(0) < 32) this.fail();
        decoded += char;
      }
      textLength += 1;
      if (textLength > MAX_STRING_CHARS) {
        throw new ReviewJsonError('Review JSON string exceeds the size limit');
      }
    }
  }

  private number(): void {
    const rest = this.content.slice(this.cursor);
    const token = rest.match(/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/u)?.[0];
    if (!token) this.fail();
    this.cursor += token.length;
    if (!Number.isFinite(Number(token))) this.fail();
  }

  private keyword(expected: 'true' | 'false' | 'null'): void {
    for (const char of expected) this.expect(char);
  }

  private value(depth: number): void {
    if (depth > MAX_JSON_DEPTH) {
      throw new ReviewJsonError('Review JSON exceeds the nesting limit');
    }
    this.whitespace();
    const char = this.peek();
    if (char === '{') this.object(depth + 1);
    else if (char === '[') this.array(depth + 1);
    else if (char === '"') { this.string(); }
    else if (char === 't') this.keyword('true');
    else if (char === 'f') this.keyword('false');
    else if (char === 'n') this.keyword('null');
    else this.number();
  }

  private object(depth: number): void {
    this.expect('{');
    this.whitespace();
    if (this.peek() === '}') { this.take(); return; }
    const names = new Set<string>();
    while (true) {
      this.whitespace();
      if (this.peek() !== '"') this.fail();
      const name = this.string();
      if (names.has(name)) throw new ReviewJsonError('Duplicate field in review JSON');
      names.add(name);
      this.member();
      this.whitespace();
      this.expect(':');
      this.value(depth);
      this.whitespace();
      const separator = this.take();
      if (separator === '}') return;
      if (separator !== ',') this.fail();
    }
  }

  private array(depth: number): void {
    this.expect('[');
    this.whitespace();
    if (this.peek() === ']') { this.take(); return; }
    while (true) {
      this.member();
      this.value(depth);
      this.whitespace();
      const separator = this.take();
      if (separator === ']') return;
      if (separator !== ',') this.fail();
    }
  }

  parse(): unknown {
    this.value(0);
    this.whitespace();
    if (this.cursor !== this.content.length) this.fail();
    try {
      return JSON.parse(this.content) as unknown;
    } catch {
      this.fail();
    }
  }
}

/** Enforce file limits before decoding long untrusted review documents. */
export function parseStrictJson(content: string): unknown {
  if (content.length > 16 * 1024 * 1024 || content.length === 0) {
    throw new ReviewJsonError('Review JSON exceeds the file size limit');
  }
  return new JsonScanner(content).parse();
}

/** Raw packet hash is of Python canonical JSON bytes, excluding its final LF. */
export function unframeCanonicalJson(raw: Uint8Array): Uint8Array {
  if (raw.byteLength === 0) throw new ReviewJsonError('Review packet is empty');
  if (raw[raw.byteLength - 1] === 10) {
    return raw.subarray(0, raw.byteLength - 1);
  }
  return raw;
}

export function hex(bytes: Uint8Array): string {
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function sha256(bytes: Uint8Array): Promise<string> {
  if (!globalThis.crypto?.subtle) {
    throw new ReviewJsonError('Secure browser hashing is unavailable. Use HTTPS or localhost.');
  }
  // Copy into a concrete ArrayBuffer to be compatible with typed-array views
  // whose underlying storage may be shared or sliced.
  const buffer = new ArrayBuffer(bytes.byteLength);
  new Uint8Array(buffer).set(bytes);
  return hex(new Uint8Array(await globalThis.crypto.subtle.digest('SHA-256', buffer)));
}

export async function loadJsonFile(file: File, maximumBytes: number): Promise<{
  raw: Uint8Array; value: unknown;
}> {
  if (file.size === 0 || file.size > maximumBytes) {
    throw new ReviewJsonError('Selected JSON file is empty or too large');
  }
  const raw = new Uint8Array(await file.arrayBuffer());
  if (raw.byteLength > maximumBytes) throw new ReviewJsonError('Review file changed during reading');
  let content: string;
  try { content = new TextDecoder('utf-8', { fatal: true }).decode(raw); }
  catch { throw new ReviewJsonError('Review file must use valid UTF-8'); }
  return { raw, value: parseStrictJson(content) };
}


/** Canonical JSON for restricted event protocols, compatible with Python's
 * json.dumps(sort_keys=True, separators=(',', ':'), ensure_ascii=False).
 * This is not a general PDF-report serializer: floating point coordinates
 * need source bytes, not a JS reserialization. Event numbers are safe ints.
 */
export function canonicalReviewData(value: unknown): string {
  if (value === null) return 'null';
  if (typeof value === 'string') {
    if (/\uD800(?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(value)) {
      throw new ReviewJsonError('Malformed surrogate in private review text');
    }
    return JSON.stringify(value);
  }
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value)) {
      throw new ReviewJsonError('Non-integral or unsafe number in review event');
    }
    return String(value);
  }
  if (Array.isArray(value)) return `[${value.map(canonicalReviewData).join(',')}]`;
  if (value === undefined || typeof value !== 'object' ||
      Object.getPrototypeOf(value) !== Object.prototype) {
    throw new ReviewJsonError('Unsupported private review JSON value');
  }
  const object = value as Record<string, unknown>;
  return `{${Object.keys(object).sort().map(key =>
    `${canonicalReviewData(key)}:${canonicalReviewData(object[key])}`).join(',')}}`;
}

export async function canonicalReviewDigest(value: unknown): Promise<string> {
  return sha256(new TextEncoder().encode(canonicalReviewData(value)));
}
