import { useEffect, useId, useRef, useState, type CSSProperties } from 'react';
import {
  accentInk, APPEARANCE_FIELDS, APPEARANCE_KEY, appearanceFromStorage, DARK_PALETTE,
  DEFAULT_APPEARANCE, LIGHT_PALETTE, paletteIssues, readPalette,
  type Appearance, type Palette, type ThemeMode,
} from './appearance';

const FIELD_LABELS: Record<keyof Palette, string> = {
  background: 'Page background', surface: 'Panel surface', text: 'Text', accent: 'Links and buttons',
};

export function useWorkspaceAppearance() {
  const [appearance, setAppearance] = useState<Appearance>(() => {
    try { return appearanceFromStorage(localStorage.getItem(APPEARANCE_KEY)); }
    catch { return DEFAULT_APPEARANCE; }
  });
  const [draft, setDraft] = useState<Palette | null>(null);
  const [savedOnDevice, setSavedOnDevice] = useState(true);
  const reactId = useId();
  const editorRef = useRef<HTMLFieldSetElement>(null);
  const customizeRef = useRef<HTMLButtonElement>(null);
  const pickerRef = useRef<HTMLSelectElement>(null);
  const editing = Boolean(draft);

  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === APPEARANCE_KEY) setAppearance(appearanceFromStorage(event.newValue));
    };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, []);

  useEffect(() => {
    if (editing) editorRef.current?.querySelector('input')?.focus();
  }, [editing]);

  function persist(next: Appearance) {
    setAppearance(next);
    try {
      localStorage.setItem(APPEARANCE_KEY, JSON.stringify(next));
      setSavedOnDevice(true);
    } catch {
      setSavedOnDevice(false);
    }
  }

  function startingPalette(): Palette {
    if (appearance.custom) return appearance.custom;
    const systemDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    return appearance.mode === 'dark' || (appearance.mode === 'system' && systemDark)
      ? DARK_PALETTE : LIGHT_PALETTE;
  }

  function choose(mode: ThemeMode) {
    if (mode === 'custom' && !appearance.custom) {
      setDraft({ ...startingPalette() });
      return;
    }
    setDraft(null);
    persist({ ...appearance, mode });
  }

  function closeEditor() {
    setDraft(null);
    customizeRef.current?.focus();
  }

  const issues = draft ? paletteIssues(draft) : [];
  const validDraft = draft && !issues.length ? readPalette(draft) : null;
  const activePalette = validDraft ?? (appearance.mode === 'custom' ? appearance.custom : null);
  const mode: ThemeMode = activePalette ? 'custom' : appearance.mode;
  const style = activePalette ? {
    '--workspace-background': activePalette.background,
    '--workspace-paper': activePalette.surface,
    '--workspace-ink': activePalette.text,
    '--workspace-blue': activePalette.accent,
    '--workspace-on-accent': accentInk(activePalette.accent),
    colorScheme: surfaceScheme(activePalette.surface),
  } as CSSProperties : undefined;

  const controls = (
    <div className="workspace-theme">
      <label className="theme-picker">
        <span>Theme</span>
        <select value={editing ? 'custom' : appearance.mode} ref={pickerRef} onChange={event => choose(event.target.value as ThemeMode)}>
          <option value="system">System</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
          <option value="custom">Custom</option>
        </select>
      </label>
      <button type="button" className="theme-edit" ref={customizeRef} aria-expanded={editing}
        onClick={() => editing ? closeEditor() : setDraft({ ...startingPalette() })}>
        {editing ? 'Close theme editor' : 'Customize'}
      </button>
      {!savedOnDevice &&
        <span className="theme-save-state" role="status">Theme applies here, but browser storage is unavailable.</span>}
    </div>
  );

  const editor = draft && (
    <fieldset ref={editorRef} className="theme-editor" aria-describedby={`${reactId}-instructions`}
      onKeyDown={event => { if (event.key === 'Escape') closeEditor(); }}>
      <legend>Create a custom theme</legend>
      <p id={`${reactId}-instructions`}>
        Use the picker or type a hex code. Changes preview when legible and only save on this device.
      </p>
      <div className="theme-fields">
        {APPEARANCE_FIELDS.map(field => (
          <div className="theme-field" key={field}>
            <label htmlFor={`${reactId}-${field}`}>{FIELD_LABELS[field]}</label>
            <input id={`${reactId}-${field}`} type="text" maxLength={7} spellCheck={false}
              autoComplete="off" value={draft[field]}
              onChange={event => setDraft({ ...draft, [field]: event.target.value })} />
            <input type="color" aria-label={`Pick ${FIELD_LABELS[field].toLowerCase()} color`}
              value={readPalette({ ...LIGHT_PALETTE, [field]: draft[field] })?.[field] ?? LIGHT_PALETTE[field]}
              onChange={event => setDraft({ ...draft, [field]: event.target.value })} />
          </div>
        ))}
      </div>
      <div className="theme-feedback" role="status" aria-live="polite">
        {issues.length ? <ul>{issues.map(issue => <li key={issue}>{issue}</li>)}</ul>
          : <span>Text and link contrast checks passed.</span>}
      </div>
      <div className="theme-actions">
        <button type="button" onClick={() => setDraft({ ...LIGHT_PALETTE })}>Reset colors</button>
        <button type="button" onClick={closeEditor}>Cancel</button>
        <button type="button" className="theme-save" disabled={!validDraft} onClick={() => {
          if (!validDraft) return;
          persist({ mode: 'custom', custom: validDraft });
          setDraft(null);
          pickerRef.current?.focus();
        }}>Save custom theme</button>
      </div>
    </fieldset>
  );

  return { controls, editor, mode, style };
}

function surfaceScheme(surface: string): 'light' | 'dark' {
  return accentInk(surface) === '#ffffff' ? 'dark' : 'light';
}
