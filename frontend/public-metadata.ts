/** Build-time policy. Never reads report data, location, uploaded names or query parameters. */
export const publicPages = {
  'index.html': '',
  'about.html': 'about.html',
  'privacy.html': 'privacy.html',
  'terms.html': 'terms.html',
} satisfies Record<string, string>;

const allowedPublishBase = /^https:\/\/(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*(?:\/[A-Za-z0-9_-]+)*\/$/u;

function canonicalBase(value: string): URL {
  // Refuse credentials, non-default ports, non-HTTPS URLs, encoded paths,
  // queries, fragments, and noncanonical spellings rather than repairing them.
  if (!allowedPublishBase.test(value)) throw new Error('Invalid public showcase base URL');
  const url = new URL(value);
  if (url.href !== value || /\.(?:localhost|local|test|invalid|example)$/u.test(url.hostname)) {
    throw new Error('Invalid public showcase base URL');
  }
  return url;
}

export function publicationMetadata(mode: string, page: string, baseValue?: string) {
  if (mode !== 'showcase' || !baseValue) return { robots: 'noindex, nofollow' } as const;
  const base = canonicalBase(baseValue);
  if (!Object.hasOwn(publicPages, page)) return { robots: 'noindex, follow' } as const;
  const path = publicPages[page as keyof typeof publicPages];
  return { robots: 'index, follow', canonical: new URL(path, base).href } as const;
}

// HTML entities present in the fixed source titles and descriptions.
const decode = (text: string) => text.replace(/&amp;/gu, '&').replace(/&quot;/gu, '"');

export function publicPreviewFields(html: string) {
  const title = html.match(/<title>([^<]+)<\/title>/u)?.[1];
  const description = html.match(/<meta name="description" content="([^"]+)"\s*\/?\s*>/u)?.[1];
  if (!title || !description) throw new Error('Missing static preview title or description');
  return { title: decode(title), description: decode(description) };
}
