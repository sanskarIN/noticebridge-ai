export type ThemeMode = 'system' | 'light' | 'dark' | 'custom';

export type Palette = {
  background: string;
  surface: string;
  text: string;
  accent: string;
};

export type Appearance = { mode: ThemeMode; custom: Palette | null };
export const APPEARANCE_KEY = 'noticebridge.appearance.v1';
export const DEFAULT_APPEARANCE: Appearance = { mode: 'system', custom: null };

export const LIGHT_PALETTE: Palette = {
  background: '#f4f7fb', surface: '#ffffff', text: '#162540', accent: '#164ca4',
};
export const DARK_PALETTE: Palette = {
  background: '#101727', surface: '#182238', text: '#e8effb', accent: '#acc8ff',
};
export const APPEARANCE_FIELDS: readonly (keyof Palette)[] = [
  'background', 'surface', 'text', 'accent',
];

const hexColor = /^#[0-9a-f]{6}$/i;

function luminance(hex: string): number {
  const channels = [1, 3, 5].map(offset => Number.parseInt(hex.slice(offset, offset + 2), 16) / 255);
  const linear = channels.map(x => x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
  return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
}

export function contrastRatio(a: string, b: string): number {
  const [first, second] = [luminance(a), luminance(b)];
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
}

export function readPalette(input: unknown): Palette | null {
  if (!input || typeof input !== 'object') return null;
  const values = input as Partial<Record<keyof Palette, unknown>>;
  const result = {} as Palette;
  for (const key of APPEARANCE_FIELDS) {
    const value = values[key];
    if (typeof value !== 'string' || !hexColor.test(value)) return null;
    result[key] = value.toLowerCase();
  }
  return result;
}

export function paletteIssues(palette: Palette): string[] {
  const parsed = readPalette(palette);
  if (!parsed) return ['Use a six-digit hex color such as #164ca4 in each field.'];
  const issues: string[] = [];
  for (const bound of ['background', 'surface'] as const) {
    if (contrastRatio(parsed.text, parsed[bound]) < 4.5) {
      issues.push(`Text needs more contrast against the ${bound}.`);
    }
    if (contrastRatio(parsed.accent, parsed[bound]) < 4.5) {
      issues.push(`Links and controls need more accent contrast against the ${bound}.`);
    }
  }
  return issues;
}

export function appearanceFromStorage(raw: string | null): Appearance {
  if (!raw) return DEFAULT_APPEARANCE;
  try {
    const data = JSON.parse(raw);
    if (!data || !['system', 'light', 'dark', 'custom'].includes(data.mode)) {
      return DEFAULT_APPEARANCE;
    }
    const palette = readPalette(data.custom);
    const custom = palette && !paletteIssues(palette).length ? palette : null;
    return { mode: data.mode === 'custom' && !custom ? 'system' : data.mode, custom };
  } catch {
    return DEFAULT_APPEARANCE;
  }
}

export function accentInk(accent: string): '#000000' | '#ffffff' {
  return contrastRatio(accent, '#000000') >= contrastRatio(accent, '#ffffff')
    ? '#000000' : '#ffffff';
}
