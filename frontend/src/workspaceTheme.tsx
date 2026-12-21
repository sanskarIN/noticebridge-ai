import { useEffect, useState, type CSSProperties } from 'react';

type Palette = { page: string; text: string; accent: string };
type Theme = 'paper' | 'contrast' | 'custom';
const KEY = 'noticebridge-workspace-theme-v1';
const PAPER: Palette = { page: '#f6f4ed', text: '#222c25', accent: '#24493b' };
const CONTRAST: Palette = { page: '#ffffff', text: '#121212', accent: '#003e32' };
const validHex = /^#[\da-f]{6}$/i;

function channels(hex: string) {
  return [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
}
function mix(a: string, b: string, amount: number) {
  const other = channels(b);
  return '#' + channels(a).map((x, i) =>
    Math.round(x * (1 - amount) + other[i] * amount).toString(16).padStart(2, '0')).join('');
}
function luminosity(c: string) {
  const linear = channels(c).map(x => {
    const n = x / 255;
    return n <= .04045 ? n / 12.92 : ((n + .055) / 1.055) ** 2.4;
  });
  return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2];
}
function ratio(a: string, b: string) {
  const x = luminosity(a), y = luminosity(b);
  return (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
}
function validPalette(value: unknown): value is Palette {
  if (!value || typeof value !== 'object') return false;
  const { page, text, accent } = value as Partial<Palette>;
  return typeof page === 'string' && typeof text === 'string' && typeof accent === 'string' &&
    [page, text, accent].every(c => validHex.test(c)) &&
    [page, mix(page, text, .065)].every(bg => ratio(text, bg) >= 4.5 && ratio(accent, bg) >= 4.5);
}
function load() {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? 'null');
    if (value && validPalette(value.custom) &&
        ['paper', 'contrast', 'custom'].includes(value.theme)) {
      return value as { theme: Theme; custom: Palette };
    }
  } catch { /* Storage unavailable or invalid; fall back to Paper. */ }
  return { theme: 'paper' as Theme, custom: PAPER };
}

export function useWorkspaceTheme() {
  const [current, setCurrent] = useState(load);
  const [draft, setDraft] = useState(current.custom);
  const [message, setMessage] = useState('');
  useEffect(() => {
    try { localStorage.setItem(KEY, JSON.stringify(current)); }
    catch { /* Keep the current session usable when storage is unavailable. */ }
  }, [current]);
  const selected = current.theme === 'custom' ? current.custom : CONTRAST;
  const canApply = validPalette(draft);
  const panel = mix(selected.page, selected.text, .065);
  const style: CSSProperties | undefined = current.theme === 'paper' ? undefined : {
    '--paper': selected.page,
    '--sheet': selected.page,
    '--panel': panel,
    // The custom palette validator checks the accent against this panel.
    ...(current.theme === 'custom' ? { '--positive-bg': panel } : {}),
    '--ink': selected.text,
    '--muted': selected.text,
    '--line': mix(selected.page, selected.text, .35),
    '--control-line': selected.text,
    '--accent': selected.accent,
    '--accent-hover': selected.accent,
    '--on-accent': ratio(selected.accent, '#ffffff') >= 4.5 ? '#ffffff' : '#000000',
    colorScheme: luminosity(selected.page) < .35 ? 'dark' : 'light',
  } as CSSProperties;

  const control = <details className="workspace-theme">
    <summary>Appearance</summary>
    <div className="workspace-theme-panel">
      <label>Workspace theme
        <select value={current.theme} onChange={event => {
          const theme = event.target.value as Theme;
          setCurrent({ ...current, theme });
          setMessage('');
        }}>
          <option value="paper">Paper</option>
          <option value="contrast">High contrast</option>
          <option value="custom">Custom</option>
        </select>
      </label>
      <fieldset>
        <legend>Custom colors</legend>
        {(['page', 'text', 'accent'] as const).map(key =>
          <label key={key}>{key === 'page' ? 'Background' : key === 'text' ? 'Text' : 'Accent'}
            <input type="color" value={draft[key]} onChange={event => {
              setDraft({ ...draft, [key]: event.target.value });
              setMessage('');
            }} />
          </label>)}
      </fieldset>
      {!canApply && <p role="status">Text and accent need more contrast against the background.</p>}
      <button type="button" className="review-button" disabled={!canApply} onClick={() => {
        if (!validPalette(draft)) return;
        setCurrent({ theme: 'custom', custom: draft });
        setMessage('Custom theme applied.');
      }}>Apply custom theme</button>
      {message && <p role="status">{message}</p>}
    </div>
  </details>;
  return { style, control };
}
