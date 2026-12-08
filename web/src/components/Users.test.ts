// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Site, SiteUser, Users as UsersBody } from '../lib/types';
import Users from './Users.svelte';

const api = vi.hoisted(() => ({
  gets: {} as Record<string, unknown>,
  sent: [] as { method: string; path: string; body: unknown }[],
  fail: null as Error | null,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) => Promise.resolve(api.gets[path]),
  send: (method: string, path: string, body?: unknown) => {
    api.sent.push({ method, path, body });
    return api.fail ? Promise.reject(api.fail) : Promise.resolve(null);
  },
}));

const settle = () => new Promise((done) => setTimeout(done));
const AT = '2026-12-04T18:30:00Z';
const ADMIN = 'admin@example.com';

function user(email: string, role: SiteUser['role'], over: Partial<SiteUser> = {}): SiteUser {
  const file = role === 'admin';
  return {
    email,
    role,
    added_by: file ? null : ADMIN,
    added_at: file ? null : AT,
    changed_by: null,
    changed_at: null,
    ...over,
  };
}

function listing(over: Partial<UsersBody> = {}): UsersBody {
  return {
    source: 'database',
    list_written: true,
    users: [
      user(ADMIN, 'admin'),
      user('op@example.com', 'operator', { changed_by: ADMIN, changed_at: AT }),
      user('viewer@example.com', 'viewer'),
    ],
    ...over,
  };
}

function site(source: Site['users_source']): Site {
  return { users_source: source, timezone: 'UTC' } as unknown as Site;
}

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
    this.dispatchEvent(new Event('close'));
  };
  api.gets = { '/users': listing() };
  api.sent = [];
  api.fail = null;
  app.me = null;
  app.reloadSite = vi.fn(() => Promise.resolve());
});

const dialog = (name: string) =>
  [...document.querySelectorAll('dialog')].find((d) => d.textContent!.includes(name))!;
const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ');
const confirmIn = (d: HTMLDialogElement) => d.querySelector('button.primary') as HTMLButtonElement;

test('under the LAN-only verifier there is no section', () => {
  app.site = site(null);
  render(Users);
  expect(screen.queryByRole('heading', { name: 'Users' })).toBeNull();
});

test('before the switch it offers the switch, listing what it copies', async () => {
  app.site = site('config');
  api.gets['/users/import'] = {
    users: [
      { email: 'family@example.com', role: 'viewer' },
      { email: 'op@example.com', role: 'operator' },
    ],
    admins: 1,
  };
  render(Users);
  expect(screen.queryByRole('combobox')).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Manage users in Sensable' }));
  await settle();
  const d = dialog('family@example.com');
  expect(d.open).toBe(true);
  expect(text(d)).toContain('family@example.com: viewer');
  expect(text(d)).toContain('op@example.com: operator');
  expect(text(d)).toContain('1 admin');
  expect(text(d)).toContain('This is one-way');
  await fireEvent.click(confirmIn(d));
  await settle();
  expect(api.sent).toEqual([{ method: 'POST', path: '/users/import', body: undefined }]);
  expect(app.reloadSite).toHaveBeenCalled();
});

test('after the switch, the list with who and when, and no controls on an admin', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  const [admin, op, viewer] = screen.getAllByRole('listitem') as [
    HTMLElement,
    HTMLElement,
    HTMLElement,
  ];
  const items = [admin, op, viewer];
  expect(items.map((i) => i.querySelector('.email')!.textContent)).toEqual([
    ADMIN,
    'op@example.com',
    'viewer@example.com',
  ]);
  expect(text(admin)).toContain('Admin');
  expect(admin.querySelector('select, button')).toBeNull();
  expect(text(op)).toContain(`Added by ${ADMIN}`);
  expect(text(op)).toContain(`Changed by ${ADMIN}`);
  expect(text(viewer)).not.toContain('Changed by');
  const role = screen.getByRole('combobox', {
    name: 'Role for op@example.com',
  }) as HTMLSelectElement;
  expect(role.value).toBe('operator');
  expect(screen.getByRole('button', { name: 'Remove viewer@example.com' })).toBeTruthy();
  expect(screen.getByText('Admins are added on the host.')).toBeTruthy();
});

test('adding a user is confirmed first, naming what the role allows', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  const email = screen.getByRole('textbox', { name: 'Email' }) as HTMLInputElement;
  expect((screen.getByRole('combobox', { name: 'Role' }) as HTMLSelectElement).value).toBe(
    'viewer',
  );
  await fireEvent.input(email, { target: { value: 'new@example.com' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Add user' }));
  await settle();
  const d = dialog('will be able to sign in');
  expect(d.open).toBe(true);
  expect(text(d)).toContain(
    'new@example.com will be able to sign in and see every device and alert',
  );
  expect(text(d)).not.toContain('control devices');
  expect(api.sent).toEqual([]);
  await fireEvent.click(confirmIn(d));
  await settle();
  expect(api.sent).toEqual([
    { method: 'POST', path: '/users', body: { email: 'new@example.com', role: 'viewer' } },
  ]);
});

test('adding an operator names device control', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  await fireEvent.input(screen.getByRole('textbox', { name: 'Email' }), {
    target: { value: 'new@example.com' },
  });
  await fireEvent.change(screen.getByRole('combobox', { name: 'Role' }), {
    target: { value: 'operator' },
  });
  await fireEvent.click(screen.getByRole('button', { name: 'Add user' }));
  await settle();
  expect(text(dialog('will be able to sign in'))).toContain(
    'and control devices when device control is on',
  );
});

test('a refused add is announced and focus returns to the email field', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  api.fail = new ApiError(409, 'new@example.com can already sign in');
  const email = screen.getByRole('textbox', { name: 'Email' }) as HTMLInputElement;
  await fireEvent.input(email, { target: { value: 'new@example.com' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Add user' }));
  await settle();
  await fireEvent.click(confirmIn(dialog('will be able to sign in')));
  await settle();
  expect(screen.getByRole('alert').textContent).toContain('can already sign in');
  expect(document.activeElement).toBe(email);
  expect(email.value).toBe('new@example.com');
});

test('raising a viewer is confirmed first; cancelling keeps the role', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  const role = screen.getByRole('combobox', {
    name: 'Role for viewer@example.com',
  }) as HTMLSelectElement;
  await fireEvent.change(role, { target: { value: 'operator' } });
  await settle();
  const d = dialog('Make viewer@example.com an operator');
  expect(d.open).toBe(true);
  expect(text(d)).toContain('control devices when device control is on');
  expect(api.sent).toEqual([]);
  (d.querySelector('button:not(.primary)') as HTMLButtonElement).click();
  await settle();
  expect(role.value).toBe('viewer');
  await fireEvent.change(role, { target: { value: 'operator' } });
  await settle();
  await fireEvent.click(confirmIn(dialog('Make viewer@example.com an operator')));
  await settle();
  expect(api.sent).toEqual([
    {
      method: 'PATCH',
      path: '/users?email=viewer%40example.com',
      body: { role: 'operator' },
    },
  ]);
});

test('lowering an operator is sent at once', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  await fireEvent.change(screen.getByRole('combobox', { name: 'Role for op@example.com' }), {
    target: { value: 'viewer' },
  });
  await settle();
  expect([...document.querySelectorAll('dialog')].some((d) => d.open)).toBe(false);
  expect(api.sent).toEqual([
    { method: 'PATCH', path: '/users?email=op%40example.com', body: { role: 'viewer' } },
  ]);
});

test('removing asks for confirmation', async () => {
  app.site = site('database');
  render(Users);
  await settle();
  await fireEvent.click(screen.getByRole('button', { name: 'Remove viewer@example.com' }));
  await settle();
  const d = dialog('Remove viewer@example.com');
  expect(d.open).toBe(true);
  expect(text(d)).toContain('will no longer be able to sign in');
  expect(api.sent).toEqual([]);
  await fireEvent.click(confirmIn(d));
  await settle();
  expect(api.sent).toEqual([
    { method: 'DELETE', path: '/users?email=viewer%40example.com', body: undefined },
  ]);
});

test('a list the sign-in proxy has not got is shown', async () => {
  app.site = site('database');
  api.gets['/users'] = listing({ list_written: false });
  render(Users);
  await settle();
  expect(screen.getByText(/^Sign-in proxy not updated: /)).toBeTruthy();
  api.gets['/users'] = listing({ list_written: false });
  api.fail = new ApiError(503, 'saved, but /data/users/users.json could not be written: denied');
  await fireEvent.click(screen.getByRole('button', { name: 'Remove viewer@example.com' }));
  await settle();
  await fireEvent.click(confirmIn(dialog('Remove viewer@example.com')));
  await settle();
  expect(screen.getByRole('alert').textContent).toBe(
    'Sign-in proxy not updated: saved, but /data/users/users.json could not be written: denied.',
  );
});

test('a switch saved without the sign-in proxy list still shows as switched', async () => {
  app.site = site('config');
  api.gets['/users/import'] = { users: [], admins: 1 };
  render(Users);
  await fireEvent.click(screen.getByRole('button', { name: 'Manage users in Sensable' }));
  await settle();
  api.fail = new ApiError(503, 'saved, but /data/users/users.json could not be written: denied');
  await fireEvent.click(confirmIn(dialog('This copies')));
  await settle();
  expect(app.reloadSite).toHaveBeenCalled();
  expect(screen.getByRole('alert').textContent).toBe(
    'Sign-in proxy not updated: saved, but /data/users/users.json could not be written: denied.',
  );
});
