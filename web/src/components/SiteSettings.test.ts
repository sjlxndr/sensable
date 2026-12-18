// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Site, SiteSettings } from '../lib/types';
import SiteSettingsSection from './SiteSettings.svelte';

const calls = vi.hoisted(() => ({
  get: vi.fn<(path: string) => Promise<unknown>>(),
  send: vi.fn<(method: string, path: string, body?: unknown) => Promise<unknown>>(),
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: calls.get,
  send: calls.send,
}));

const settle = () => new Promise((done) => setTimeout(done));

const BUILT_IN: SiteSettings = {
  user_defaults: {
    push: { enabled: true, min_severity: 'warning', resolved: true, sticky_critical: true },
    display: { theme: 'system', clock: null, range_hours: 24 },
  },
  branding: { description: 'Zigbee sensor monitoring and alerts', theme_color: '#0f1416' },
  site: { name: 'Test Site', timezone: 'America/Chicago', latitude: null, longitude: null },
  site_source: 'config',
  units: { temperature: 'fahrenheit' },
  retention: { raw_messages: '20d', readings: '100d' },
  units_retention_source: 'config',
  icons: {
    source: 'built-in',
    urls: {
      icon_192: '/icons/icon-192.png',
      icon_512: '/icons/icon-512.png',
      maskable_512: '/icons/icon-maskable-512.png',
      apple_180: '/icons/apple-touch-icon.png',
    },
  },
};

let answer: SiteSettings;

beforeEach(() => {
  answer = structuredClone(BUILT_IN);
  calls.get.mockReset().mockImplementation(() => Promise.resolve(structuredClone(answer)));
  calls.send.mockReset().mockImplementation(() => Promise.resolve(structuredClone(answer)));
  app.site = { name: 'My Garden' } as unknown as Site;
  app.reloadSite = vi.fn(() => Promise.resolve());
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
    this.dispatchEvent(new Event('close'));
  };
  vi.spyOn(Intl, 'supportedValuesOf').mockReturnValue(['America/Chicago', 'Europe/Paris']);
});

const group = (name: string) => within(screen.getByRole('group', { name }));
const defaults = () => group("Defaults for each user's preferences");
const installed = () => group('Installed app');
/** The section's own status line, outside every group; Units and retention has its own. */
const siteStatus = () => screen.getAllByRole('status').find((s) => !s.closest('fieldset'))!;

async function shown(): Promise<void> {
  render(SiteSettingsSection);
  await settle();
}

test('shows the values in force under a Site heading', async () => {
  await shown();
  expect(calls.get).toHaveBeenCalledWith('/site/settings');
  expect(screen.getByRole('heading', { level: 2, name: 'Site' })).toBeTruthy();
  const d = defaults();
  expect((d.getByLabelText('Send alerts') as HTMLInputElement).checked).toBe(true);
  expect((d.getByLabelText('Minimum severity') as HTMLSelectElement).value).toBe('warning');
  expect((d.getByLabelText('Theme') as HTMLSelectElement).value).toBe('system');
  expect((d.getByLabelText('Clock') as HTMLSelectElement).value).toBe('');
  expect((d.getByLabelText('Chart range') as HTMLSelectElement).value).toBe('24');
  expect(d.getByText(/a preference a user has saved is theirs/i)).toBeTruthy();
  const i = installed();
  expect((i.getByLabelText('Description') as HTMLInputElement).value).toBe(
    'Zigbee sensor monitoring and alerts',
  );
  expect((i.getByLabelText('Theme color') as HTMLInputElement).value).toBe('#0f1416');
  expect(i.getByText(/anyone who can reach Sensable can read/i)).toBeTruthy();
});

test('saving the defaults sends that group and announces it', async () => {
  await shown();
  const d = defaults();
  await fireEvent.change(d.getByLabelText('Minimum severity'), { target: { value: 'critical' } });
  await fireEvent.change(d.getByLabelText('Theme'), { target: { value: 'dark' } });
  await fireEvent.change(d.getByLabelText('Clock'), { target: { value: '24h' } });
  await fireEvent.change(d.getByLabelText('Chart range'), { target: { value: '168' } });
  await fireEvent.click(d.getByLabelText('Also notify when an alert clears'));
  await fireEvent.click(d.getByRole('button', { name: 'Save defaults' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    user_defaults: {
      push: { enabled: true, min_severity: 'critical', resolved: false, sticky_critical: true },
      display: { theme: 'dark', clock: '24h', range_hours: 168 },
    },
  });
  expect(siteStatus().textContent).toBe('Defaults saved.');
});

// WCAG 2.2, 4.1.3: a live region is announced when its text changes after it is in the page, so
// the status line is there, empty, before a save fills it.
test('the status line is in the page before a save fills it', async () => {
  await shown();
  const lines = screen.queryAllByRole('status');
  await fireEvent.click(defaults().getByRole('button', { name: 'Save defaults' }));
  await settle();
  expect(lines).toContain(screen.getByText('Defaults saved.'));
});

test("saving the installed app's details sends that group and announces it", async () => {
  await shown();
  const i = installed();
  await fireEvent.input(i.getByLabelText('Description'), {
    target: { value: 'Greenhouse watch' },
  });
  await fireEvent.input(i.getByLabelText('Theme color'), { target: { value: '#224466' } });
  await fireEvent.click(i.getByRole('button', { name: 'Save app details' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    branding: { description: 'Greenhouse watch', theme_color: '#224466' },
  });
  expect(siteStatus().textContent).toBe('App details saved.');
});

test('a refusal shows the reason in its group and keeps what was typed', async () => {
  await shown();
  const i = installed();
  await fireEvent.input(i.getByLabelText('Description'), { target: { value: 'two words' } });
  calls.send.mockRejectedValueOnce(new ApiError(422, 'description: must be one line'));
  await fireEvent.click(i.getByRole('button', { name: 'Save app details' }));
  await settle();
  expect(i.getByRole('alert').textContent).toContain('must be one line');
  expect((i.getByLabelText('Description') as HTMLInputElement).value).toBe('two words');
  expect(defaults().queryByRole('alert')).toBeNull();
});

test('a reload on the site event keeps a group with unsaved edits', async () => {
  await shown();
  await fireEvent.input(installed().getByLabelText('Description'), {
    target: { value: 'Typing' },
  });
  answer.branding.description = 'Changed elsewhere';
  answer.user_defaults.display.theme = 'dark';
  app.site = { name: 'My Garden' } as unknown as Site;
  await settle();
  expect(calls.get).toHaveBeenCalledTimes(2);
  expect((installed().getByLabelText('Description') as HTMLInputElement).value).toBe('Typing');
  expect((defaults().getByLabelText('Theme') as HTMLSelectElement).value).toBe('dark');
});

// ---------------------------------------------------------------- name, time zone and location
// docs/specs/scheduled-events.md, Behavior 1.
const naming = () => group('Name, time zone and location');
const dialog = (text: string) =>
  [...document.querySelectorAll('dialog')].find((d) => d.textContent!.includes(text))!;
const flat = (el: Element) => el.textContent!.replace(/\s+/g, ' ');

test('before the switch it shows the values in force and offers the switch', async () => {
  calls.get.mockImplementation((path) =>
    Promise.resolve(
      path === '/site/import' ? structuredClone(answer.site) : structuredClone(answer),
    ),
  );
  answer.site = { ...answer.site, latitude: 41.88, longitude: -87.63 };
  await shown();
  const n = naming();
  expect(n.queryByRole('textbox')).toBeNull();
  expect(flat(n.getByText(/Test Site/).closest('fieldset')!)).toContain('America/Chicago');
  await fireEvent.click(
    n.getByRole('button', { name: 'Manage name, time zone and location in Sensable' }),
  );
  await settle();
  expect(calls.get).toHaveBeenCalledWith('/site/import');
  const d = dialog('This copies these values');
  expect(d.open).toBe(true);
  expect(flat(d)).toContain('Name: Test Site');
  expect(flat(d)).toContain('Time zone: America/Chicago');
  expect(flat(d)).toContain('Latitude: 41.88');
  expect(flat(d)).toContain('Longitude: -87.63');
  expect(flat(d)).toContain('This is one-way');
  await fireEvent.click(screen.getByRole('button', { name: 'Switch' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('POST', '/site/import');
  expect(app.reloadSite).toHaveBeenCalled();
  expect(siteStatus().textContent).toBe(
    'The name, time zone and location are managed in Sensable now.',
  );
});

test('after the switch, a name field and a zone list with UTC first', async () => {
  answer.site_source = 'database';
  answer.site = { name: 'Test Site', timezone: 'Etc/GMT+5', latitude: 41.88, longitude: -87.63 };
  await shown();
  const n = naming();
  expect((n.getByLabelText('Name') as HTMLInputElement).value).toBe('Test Site');
  const zone = n.getByLabelText('Time zone') as HTMLSelectElement;
  expect(zone.value).toBe('Etc/GMT+5');
  const options = [...zone.options].map((o) => o.value);
  expect(options[0]).toBe('UTC');
  expect(options).toEqual(expect.arrayContaining(['America/Chicago', 'Europe/Paris', 'Etc/GMT+5']));
  expect(options.filter((o) => o === 'UTC')).toHaveLength(1);
  expect(n.queryByRole('button', { name: /manage name/i })).toBeNull();
  expect((n.getByLabelText('Latitude') as HTMLInputElement).value).toBe('41.88');
  expect((n.getByLabelText('Longitude') as HTMLInputElement).value).toBe('-87.63');
  expect(n.getByText(/sunrise and sunset events need/i)).toBeTruthy();
});

test('with no location set the fields are empty', async () => {
  answer.site_source = 'database';
  await shown();
  const n = naming();
  expect((n.getByLabelText('Latitude') as HTMLInputElement).value).toBe('');
  expect((n.getByLabelText('Longitude') as HTMLInputElement).value).toBe('');
});

test('saving sends the name and zone, and UTC can be chosen after another zone', async () => {
  answer.site_source = 'database';
  answer.site = { name: 'Test Site', timezone: 'Europe/Paris', latitude: null, longitude: null };
  await shown();
  const n = naming();
  await fireEvent.input(n.getByLabelText('Name'), { target: { value: 'Greenhouse' } });
  await fireEvent.change(n.getByLabelText('Time zone'), { target: { value: 'UTC' } });
  answer.site = { name: 'Greenhouse', timezone: 'UTC', latitude: null, longitude: null };
  await fireEvent.click(n.getByRole('button', { name: 'Save name, time zone and location' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    site: { name: 'Greenhouse', timezone: 'UTC', latitude: null, longitude: null },
  });
  expect(siteStatus().textContent).toBe('Name, time zone and location saved.');
  expect((n.getByLabelText('Time zone') as HTMLSelectElement).value).toBe('UTC');
});

test('saving sends the latitude and longitude as numbers, and clearing them sends null', async () => {
  answer.site_source = 'database';
  await shown();
  const n = naming();
  await fireEvent.input(n.getByLabelText('Latitude'), { target: { value: '41.88' } });
  await fireEvent.input(n.getByLabelText('Longitude'), { target: { value: '-87.63' } });
  answer.site = { ...answer.site, latitude: 41.88, longitude: -87.63 };
  await fireEvent.click(n.getByRole('button', { name: 'Save name, time zone and location' }));
  await settle();
  expect(calls.send).toHaveBeenLastCalledWith('PATCH', '/site/settings', {
    site: { name: 'Test Site', timezone: 'America/Chicago', latitude: 41.88, longitude: -87.63 },
  });
  expect((n.getByLabelText('Latitude') as HTMLInputElement).value).toBe('41.88');
  await fireEvent.input(n.getByLabelText('Latitude'), { target: { value: '' } });
  await fireEvent.input(n.getByLabelText('Longitude'), { target: { value: '' } });
  answer.site = { ...answer.site, latitude: null, longitude: null };
  await fireEvent.click(n.getByRole('button', { name: 'Save name, time zone and location' }));
  await settle();
  expect(calls.send).toHaveBeenLastCalledWith('PATCH', '/site/settings', {
    site: { name: 'Test Site', timezone: 'America/Chicago', latitude: null, longitude: null },
  });
});

// docs/specs/site-location-from-browser.md. A fake of the browser's location API: each call is held
// until the test answers it, with a position or an error carrying the real codes.
type Answer = { ok: (p: GeolocationPosition) => void; fail: (e: GeolocationPositionError) => void };
let located: Answer[];
const locate = vi.fn();

function withLocation(): void {
  located = [];
  locate.mockReset().mockImplementation((ok, fail) => located.push({ ok, fail }));
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: { getCurrentPosition: locate },
  });
}

const position = (latitude: number, longitude: number) =>
  ({ coords: { latitude, longitude, accuracy: 50 }, timestamp: 0 }) as GeolocationPosition;
const failure = (code: number) =>
  ({
    code,
    message: '',
    PERMISSION_DENIED: 1,
    POSITION_UNAVAILABLE: 2,
    TIMEOUT: 3,
  }) as GeolocationPositionError;

const useLocation = () => naming().getByRole('button', { name: "Use this device's location" });
const field = (label: string) => naming().getByLabelText(label) as HTMLInputElement;

async function answerCall(i: number, answer: (a: Answer) => void): Promise<void> {
  answer(located[i]!);
  await settle();
}

test("the device's location fills the fields rounded, and only the save sends them", async () => {
  answer.site_source = 'database';
  withLocation();
  await shown();
  await fireEvent.click(useLocation());
  expect(locate).toHaveBeenCalledTimes(1);
  expect(locate).toHaveBeenCalledWith(expect.any(Function), expect.any(Function), {
    enableHighAccuracy: false,
    timeout: 15000,
    maximumAge: 600000,
  });
  await answerCall(0, (a) => a.ok(position(12.34567, -45.67891)));
  expect(field('Latitude').value).toBe('12.35');
  expect(field('Longitude').value).toBe('-45.68');
  expect(siteStatus().textContent).toBe("Filled in from this device's location. Save to keep it.");
  expect(calls.send).not.toHaveBeenCalled();
  answer.site = { ...answer.site, latitude: 12.35, longitude: -45.68 };
  await fireEvent.click(
    naming().getByRole('button', { name: 'Save name, time zone and location' }),
  );
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    site: { name: 'Test Site', timezone: 'America/Chicago', latitude: 12.35, longitude: -45.68 },
  });
});

test('rounding is the same for negatives, and a value near zero fills 0', async () => {
  answer.site_source = 'database';
  withLocation();
  await shown();
  await fireEvent.click(useLocation());
  await answerCall(0, (a) => a.ok(position(-45.6751, 45.6751)));
  expect(field('Latitude').value).toBe('-45.68');
  expect(field('Longitude').value).toBe('45.68');
  await fireEvent.click(useLocation());
  await answerCall(1, (a) => a.ok(position(-0.125, 0.125)));
  expect(field('Latitude').value).toBe('-0.13');
  expect(field('Longitude').value).toBe('0.13');
  await fireEvent.click(useLocation());
  await answerCall(2, (a) => a.ok(position(-0.001, 0.004)));
  expect(field('Latitude').value).toBe('0');
  expect(field('Longitude').value).toBe('0');
  await fireEvent.click(
    naming().getByRole('button', { name: 'Save name, time zone and location' }),
  );
  await settle();
  const body = JSON.stringify(calls.send.mock.calls.at(-1)?.[2]);
  expect(body).toContain('"latitude":0,');
  expect(body).toContain('"longitude":0}');
});

test('filled-in values are edits, so a reload on the site event keeps them', async () => {
  answer.site_source = 'database';
  withLocation();
  await shown();
  await fireEvent.click(useLocation());
  await answerCall(0, (a) => a.ok(position(12.34567, -45.67891)));
  answer.site = { name: 'Theirs', timezone: 'UTC', latitude: null, longitude: null };
  app.site = { name: 'Theirs' } as unknown as Site;
  await settle();
  expect(field('Latitude').value).toBe('12.35');
  expect(field('Longitude').value).toBe('-45.68');
});

test('a pending request says so and ignores a second press', async () => {
  answer.site_source = 'database';
  withLocation();
  await shown();
  await fireEvent.click(useLocation());
  expect(siteStatus().textContent).toBe('Asking this browser for its location...');
  expect(useLocation().getAttribute('aria-disabled')).toBe('true');
  expect((useLocation() as HTMLButtonElement).disabled).toBe(false);
  await fireEvent.click(useLocation());
  expect(locate).toHaveBeenCalledTimes(1);
  await answerCall(0, (a) => a.ok(position(1.5, 2.5)));
  expect(useLocation().getAttribute('aria-disabled')).not.toBe('true');
});

test.each([
  [1, 'Location not shared: the browser was not allowed to give it.'],
  [2, 'Location unavailable on this device.'],
  [3, 'Location took too long; try again or type it.'],
])('error code %i shows its message and keeps the fields', async (code, message) => {
  answer.site_source = 'database';
  answer.site = { ...answer.site, latitude: 1.25, longitude: 2.5 };
  withLocation();
  await shown();
  await fireEvent.click(useLocation());
  await answerCall(0, (a) => a.fail(failure(code)));
  expect(naming().getByRole('alert').textContent).toBe(message);
  expect(siteStatus().textContent).toBe('');
  expect(field('Latitude').value).toBe('1.25');
  expect(field('Longitude').value).toBe('2.5');
  expect(useLocation().getAttribute('aria-disabled')).not.toBe('true');
});

test('a press clears the last alert, and the last filled-in status', async () => {
  answer.site_source = 'database';
  withLocation();
  await shown();
  await fireEvent.click(useLocation());
  await answerCall(0, (a) => a.fail(failure(1)));
  await fireEvent.click(useLocation());
  expect(naming().queryByRole('alert')).toBeNull();
  await answerCall(1, (a) => a.ok(position(1.5, 2.5)));
  await fireEvent.click(useLocation());
  expect(siteStatus().textContent).toBe('Asking this browser for its location...');
  await answerCall(2, (a) => a.fail(failure(2)));
  expect(siteStatus().textContent).toBe('');
});

test('while the area is in the file there is no location button', async () => {
  withLocation();
  await shown();
  expect(naming().queryByRole('button', { name: "Use this device's location" })).toBeNull();
});

test('a refused name shows the reason in its group and keeps what was typed', async () => {
  answer.site_source = 'database';
  await shown();
  calls.send.mockRejectedValueOnce(new ApiError(422, 'name: must be one line of printable text'));
  const n = naming();
  await fireEvent.input(n.getByLabelText('Name'), { target: { value: 'Bad\u202ename' } });
  await fireEvent.click(n.getByRole('button', { name: 'Save name, time zone and location' }));
  await settle();
  expect(n.getByRole('alert').textContent).toContain('Not saved');
  expect((n.getByLabelText('Name') as HTMLInputElement).value).toBe('Bad\u202ename');
});

test('a reload on the site event keeps an unsaved name', async () => {
  answer.site_source = 'database';
  await shown();
  await fireEvent.input(naming().getByLabelText('Name'), { target: { value: 'Mine' } });
  answer.site = { name: 'Theirs', timezone: 'UTC', latitude: null, longitude: null };
  app.site = { name: 'Theirs' } as unknown as Site;
  await settle();
  expect((naming().getByLabelText('Name') as HTMLInputElement).value).toBe('Mine');
});

// ---------------------------------------------------------------- units and retention
const unitsGroup = () => group('Units and retention');
const IMPACT = { raw_messages: 1234, readings: 56789 };

function answering(): void {
  calls.get.mockImplementation((path) => {
    if (path === '/site/units-retention/import')
      return Promise.resolve({ units: answer.units, retention: answer.retention });
    if (path.startsWith('/site/units-retention/impact')) return Promise.resolve(IMPACT);
    return Promise.resolve(structuredClone(answer));
  });
}

async function switched(): Promise<ReturnType<typeof unitsGroup>> {
  answer.units_retention_source = 'database';
  answering();
  await shown();
  return unitsGroup();
}

const days = (u: ReturnType<typeof unitsGroup>, label: string) =>
  u.getByLabelText(label) as HTMLInputElement;

test('before the switch the unit and periods in force, and the switch', async () => {
  answering();
  await shown();
  const u = unitsGroup();
  expect(u.queryByRole('spinbutton')).toBeNull();
  const text = flat(u.getByText(/config\/sensable\.yaml/).closest('fieldset')!);
  expect(text).toContain('Fahrenheit');
  expect(text).toContain('20 days');
  expect(text).toContain('100 days');
  await fireEvent.click(u.getByRole('button', { name: 'Manage units and retention in Sensable' }));
  await settle();
  expect(calls.get).toHaveBeenCalledWith('/site/units-retention/import');
  const d = dialog('This copies these values into Sensable');
  expect(d.open).toBe(true);
  expect(flat(d)).toContain('Temperature: Fahrenheit');
  expect(flat(d)).toContain('Raw messages: 20 days');
  expect(flat(d)).toContain('Readings: 100 days');
  expect(flat(d)).toContain('This is one-way');
  await fireEvent.click(within(d).getByRole('button', { name: 'Switch' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('POST', '/site/units-retention/import');
  expect(app.reloadSite).toHaveBeenCalled();
  expect(unitsGroup().getByRole('status').textContent).toContain(
    'The temperature unit and retention are managed in Sensable now.',
  );
});

test('after the switch a unit list and the periods in days', async () => {
  const u = await switched();
  expect((u.getByLabelText('Temperature') as HTMLSelectElement).value).toBe('fahrenheit');
  expect(u.getByText(/users who chose their own unit keep it/i)).toBeTruthy();
  expect(days(u, 'Raw messages (days)').value).toBe('20');
  expect(days(u, 'Readings (days)').value).toBe('100');
  expect(u.queryByRole('button', { name: /manage units/i })).toBeNull();
});

test('changing only the unit sends only the unit and asks nothing', async () => {
  answer.retention.readings = '36h';
  const u = await switched();
  expect(days(u, 'Readings (days)').value).toBe('1');
  await fireEvent.change(u.getByLabelText('Temperature'), { target: { value: 'celsius' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    units: { temperature: 'celsius' },
  });
  expect(calls.get).not.toHaveBeenCalledWith(expect.stringContaining('impact'));
  expect(unitsGroup().getByRole('status').textContent).toBe('Units and retention saved.');
});

// WCAG 2.2, 4.1.3, as for the section's own status line.
test("the group's status line is in the page before a save fills it", async () => {
  const u = await switched();
  const lines = u.queryAllByRole('status');
  await fireEvent.change(u.getByLabelText('Temperature'), { target: { value: 'celsius' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(lines).toContain(u.getByText('Units and retention saved.'));
});

test('a longer period saves without asking', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '200' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    retention: { readings: '200d' },
  });
  expect(calls.get).not.toHaveBeenCalledWith(expect.stringContaining('impact'));
});

test('shortening readings names what is deleted before saving', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '30' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(calls.get).toHaveBeenCalledWith('/site/units-retention/impact?readings=30d');
  expect(calls.send).not.toHaveBeenCalled();
  const d = dialog('This deletes about');
  expect(d.open).toBe(true);
  expect(flat(d)).toContain(
    'This deletes about 1,234 raw messages and 56,789 readings within 10 minutes.',
  );
  expect(flat(d)).toContain(
    'Readings older than 30 days are gone: charts further back show hourly averages, and ' +
      'appliance cycles before then show nothing. It cannot be undone.',
  );
  await fireEvent.click(within(d).getByRole('button', { name: 'Delete and save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    retention: { readings: '30d' },
  });
  expect(unitsGroup().getByRole('status').textContent).toBe('Units and retention saved.');
});

test('shortening only raw messages names only them', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Raw messages (days)'), { target: { value: '7' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(calls.get).toHaveBeenCalledWith('/site/units-retention/impact?raw_messages=7d');
  const d = dialog('This deletes about');
  expect(flat(d)).toContain(
    'This deletes about 1,234 raw messages within 10 minutes. It cannot be undone.',
  );
  expect(flat(d)).not.toContain('Readings older');
});

test('Cancel keeps the form as typed and saves nothing', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '30' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  const d = dialog('This deletes about');
  await fireEvent.click(within(d).getByRole('button', { name: 'Cancel' }));
  await settle();
  expect(d.open).toBe(false);
  expect(calls.send).not.toHaveBeenCalled();
  expect(days(unitsGroup(), 'Readings (days)').value).toBe('30');
});

test('a refusal shows in the group and keeps what was typed', async () => {
  const u = await switched();
  calls.send.mockRejectedValueOnce(new ApiError(422, 'retention.readings: must be from 2d'));
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '300' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(u.getByRole('alert').textContent).toContain('Not saved');
  expect(days(u, 'Readings (days)').value).toBe('300');
});

test('a reload on the site event keeps an edited period and takes the rest', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Raw messages (days)'), { target: { value: '10' } });
  answer.units = { temperature: 'celsius' };
  answer.retention = { raw_messages: '25d', readings: '90d' };
  app.site = { name: 'My Garden' } as unknown as Site;
  await settle();
  expect(days(unitsGroup(), 'Raw messages (days)').value).toBe('10');
  expect(days(unitsGroup(), 'Readings (days)').value).toBe('90');
  expect((unitsGroup().getByLabelText('Temperature') as HTMLSelectElement).value).toBe('celsius');
});

test('a cleared period is refused in the group without a request', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(calls.send).not.toHaveBeenCalled();
  expect(u.getByRole('alert').textContent).toBe('Not saved: enter a number of days for Readings.');
});

test('a second save compares with the periods just saved', async () => {
  const u = await switched();
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '30' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  answer.retention.readings = '30d';
  await fireEvent.click(
    within(dialog('This deletes about')).getByRole('button', { name: 'Delete and save' }),
  );
  await settle();
  calls.get.mockClear();
  await fireEvent.input(days(u, 'Readings (days)'), { target: { value: '50' } });
  await fireEvent.click(u.getByRole('button', { name: 'Save units and retention' }));
  await settle();
  expect(calls.get).not.toHaveBeenCalledWith(expect.stringContaining('impact'));
  expect(calls.send).toHaveBeenLastCalledWith('PATCH', '/site/settings', {
    retention: { readings: '50d' },
  });
});
