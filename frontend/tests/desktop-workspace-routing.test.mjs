import test from 'node:test';
import assert from 'node:assert/strict';
import { navigateDesktopWorkspace } from '../src/desktopWorkspaceRouting.ts';

function input(overrides = {}) {
  let prevented = false;
  const event = {
    button: 0, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, defaultPrevented: false,
    preventDefault() { prevented = true; },
    ...overrides,
  };
  return { event, prevented: () => prevented };
}

test('regular desktop workspace transition only emits fixed paths, null state, and a route event', () => {
  const calls = [];
  const host = {
    history: { pushState(...args) { calls.push(args); } },
    dispatchEvent(event) { calls.push(event.type); return true; },
    get sessionStorage() { assert.fail('the route must never access session storage'); },
  };
  for (const view of ['chat', 'compare', 'batch']) {
    const click = input();
    navigateDesktopWorkspace(click.event, view, host);
    assert.equal(click.prevented(), true);
    assert.deepEqual(calls.splice(0), [[null, '', '?view=' + view], 'popstate']);
  }
});

test('modified and canceled events are left alone, with no credential sharing', () => {
  for (const modifier of [{ ctrlKey: true }, { shiftKey: true }, { altKey: true }, { metaKey: true },
    { defaultPrevented: true }, { button: 1 }]) {
    const click = input(modifier);
    navigateDesktopWorkspace(click.event, 'compare', {
      get history() { assert.fail('modified event must not transfer private state'); },
    });
    assert.equal(click.prevented(), false);
  }
});
