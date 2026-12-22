/** The desktop build alone may consume its launch fragment; ordinary web builds never do. */
export const DESKTOP_ONLY = import.meta.env.MODE === 'desktop';
const validToken = /^[A-Za-z0-9_-]{43}$/u;
const key = 'noticebridge.desktop.session.v1';

function loadDesktopSession(): string | undefined {
  if (!DESKTOP_ONLY || window.location.hostname !== '127.0.0.1'
      || window.location.protocol !== 'http:' || !window.location.port
      || !document.querySelector('meta[name="noticebridge-runtime"][content="desktop"]')) return;
  const prefix = '#nb-session=';
  if (window.location.hash.startsWith(prefix)) {
    const token = window.location.hash.slice(prefix.length);
    // Never leave the fragment in the visible URL or browser history.
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
    if (!validToken.test(token)) return;
    try { window.sessionStorage.setItem(key, token); } catch { /* memory-only session */ }
    return token;
  }
  try {
    const token = window.sessionStorage.getItem(key);
    if (token && validToken.test(token)) return token;
  } catch { /* unavailable storage requires an explicit launcher session */ }
}

export const desktopSession = loadDesktopSession();