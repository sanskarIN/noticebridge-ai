export type DesktopWorkspace = 'chat' | 'compare' | 'batch';
type InTabNavigation = Pick<MouseEvent, 'button' | 'altKey' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'defaultPrevented' | 'preventDefault'>;
type NavigationHost = Pick<Window, 'history' | 'dispatchEvent'>;

const workspaceSearch: Record<DesktopWorkspace, string> = {
  chat: '?view=chat', compare: '?view=compare', batch: '?view=batch',
};

/** Only predefined workspace destinations; no session or PDF data crosses navigation. */
export function navigateDesktopWorkspace(
  event: InTabNavigation, workspace: DesktopWorkspace, host: NavigationHost = window,
): void {
  if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  host.history.pushState(null, '', workspaceSearch[workspace]);
  host.dispatchEvent(new Event('popstate'));
}
