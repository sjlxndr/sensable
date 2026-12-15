// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { DesignationType } from '../designations/kind';
import { router } from '../lib/router.svelte';
import { app } from '../lib/state.svelte';
import type { Device, Property, Site } from '../lib/types';
import {
  probeKinded,
  probeType,
  probeTypeOther,
  type ProbeDesignation,
  type ProbeKindedDesignation,
} from '../testing/probes';
import DeviceSettings from './DeviceSettings.svelte';

const types = vi.hoisted(() => ({}) as Record<string, DesignationType>);
vi.mock('../designations/registry', () => ({ DESIGNATION_TYPES: types }));

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
const refusals = vi.hoisted(() => [] as Error[]);
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    const refused = refusals.shift();
    return refused ? Promise.reject(refused) : Promise.resolve({});
  },
}));

const prop = (property: string, type: Property['type'], unit?: string): Property => ({
  property,
  source: 'self-description',
  type,
  name: property,
  unit,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
});

const plug = (designation: ProbeDesignation | null): Device => ({
  id: '0xplug',
  transport: 'probe',
  friendly_name: 'greenhouse_plug',
  label: 'Heater outlet',
  location: null,
  type: null,
  model: null,
  vendor: null,
  description: null,
  power_source: null,
  battery_powered: false,
  in_catalog: true,
  availability: null,
  last_seen: null,
  properties: [prop('state', 'binary'), prop('power', 'numeric', 'W')],
  state: {},
  stale_after: null,
  designation,
  card_properties: null,
  stored_label: null,
  firmware: null,
});

const heater: ProbeDesignation = { kind: 'probe_type', name: 'Heater', source: 'power' };
const settle = () => new Promise((done) => setTimeout(done));
const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
  };
  sent.length = 0;
  refusals.length = 0;
  for (const k of Object.keys(types)) delete types[k];
  types.probe_type = probeType;
  app.site = { stale_after_default: '2h', device_settings_source: 'database' } as unknown as Site;
  app.kinds = [];
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

// Issue #93: every reload of the device list replaces `device`.
describe('stale after', () => {
  test('a reload that keeps the stored value leaves an edit in progress', async () => {
    const { rerender } = render(DeviceSettings, { device: plug(null) });
    await fireEvent.input(field('Stale after'), { target: { value: '6h' } });
    await rerender({ device: plug(null) });
    expect(field('Stale after').value).toBe('6h');
    await rerender({ device: { ...plug(null), stale_after: '3h' } });
    expect(field('Stale after').value).toBe('3h');
  });
});

describe('designation', () => {
  test('sets a designation from a device without one', async () => {
    render(DeviceSettings, { device: plug(null) });
    const kind = screen.getByLabelText('Designation kind') as HTMLSelectElement;
    expect([...kind.options].map((o) => [o.value, o.textContent])).toEqual([
      ['probe_type', 'Probe type'],
    ]);
    expect(kind.value).toBe('probe_type');
    expect(field('Probe source').value).toBe('state');
    await fireEvent.input(field('Probe name'), { target: { value: 'Heater' } });
    expect(screen.queryByRole('button', { name: 'Remove designation' })).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Save designation' }));
    await settle();

    expect(sent.at(-1)).toEqual({
      method: 'PATCH',
      path: '/devices/0xplug/settings',
      body: { designation: { kind: 'probe_type', name: 'Heater', source: 'state' } },
    });
    expect(screen.getByRole('status').textContent).toContain('Designation saved.');
  });

  test('a reload that keeps the stored designation leaves an edit in progress', async () => {
    const { rerender } = render(DeviceSettings, { device: plug(heater) });
    await fireEvent.input(field('Probe name'), { target: { value: 'Space heater' } });
    await rerender({ device: plug({ ...heater }) });
    expect(field('Probe name').value).toBe('Space heater');
    await rerender({ device: plug({ ...heater, name: 'Pump' }) });
    expect(field('Probe name').value).toBe('Pump');
  });

  test('a reload leaves the fields of a new designation as edited', async () => {
    const { rerender } = render(DeviceSettings, { device: plug(null) });
    await fireEvent.input(field('Probe source'), { target: { value: 'power' } });
    await rerender({ device: plug(null) });
    expect(field('Probe source').value).toBe('power');
  });

  test('shows the designation held and removes it', async () => {
    render(DeviceSettings, { device: plug(heater) });
    expect(field('Probe name').value).toBe('Heater');
    expect(field('Probe source').value).toBe('power');
    await fireEvent.click(screen.getByRole('button', { name: 'Remove designation' }));
    await settle();

    expect(sent.at(-1)).toEqual({
      method: 'PATCH',
      path: '/devices/0xplug/settings',
      body: { designation: null },
    });
  });

  test('a type picked in the editor starts from its own empty value', async () => {
    types.probe_type_other = probeTypeOther;
    const d = plug(null);
    d.properties.push(prop('other', 'numeric'));
    render(DeviceSettings, { device: d });
    expect(screen.getByText('What this device probes.')).toBeTruthy();
    await fireEvent.change(screen.getByLabelText('Designation kind'), {
      target: { value: 'probe_type_other' },
    });
    expect(field('Probe source').value).toBe('other');
    expect(screen.getByText('What this device other-probes.')).toBeTruthy();
    await fireEvent.input(field('Probe source'), { target: { value: 'power' } });
    expect(screen.getByText('Probes power')).toBeTruthy();
    await fireEvent.input(field('Probe name'), { target: { value: 'Pump' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save designation' }));
    await settle();

    expect(sent.at(-1)?.body).toEqual({
      designation: { kind: 'probe_type_other', name: 'Pump', source: 'power' },
    });
  });

  // docs/specs/designation-applies.md, acceptance criterion 1.
  test('offers no designation while no installed type applies to the device', () => {
    delete types.probe_type;
    types.probe_type_other = probeTypeOther;
    render(DeviceSettings, { device: plug(null) });
    expect(screen.queryByRole('form', { name: 'Designation' })).toBeNull();
    expect(screen.queryByLabelText('Designation kind')).toBeNull();
  });

  test('offers only the types that apply to the device', () => {
    types.probe_type_other = probeTypeOther;
    render(DeviceSettings, { device: plug(null) });
    const kind = screen.getByLabelText('Designation kind') as HTMLSelectElement;
    expect([...kind.options].map((o) => o.value)).toEqual(['probe_type']);
  });

  test('offers a stored designation’s type that does not apply, so it can be removed', async () => {
    delete types.probe_type;
    types.probe_type_other = probeTypeOther;
    const other: ProbeDesignation = { kind: 'probe_type_other', name: 'Pump', source: 'power' };
    render(DeviceSettings, { device: plug(other) });
    const kind = screen.getByLabelText('Designation kind') as HTMLSelectElement;
    expect([...kind.options].map((o) => o.value)).toEqual(['probe_type_other']);
    expect(field('Probe name').value).toBe('Pump');
    await fireEvent.click(screen.getByRole('button', { name: 'Remove designation' }));
    await settle();
    expect(sent.at(-1)?.body).toEqual({ designation: null });
  });

  test('a reload keeps the type picked in the editor', async () => {
    types.probe_type_other = probeTypeOther;
    const d = () => {
      const x = plug(null);
      x.properties.push(prop('other', 'numeric'));
      return x;
    };
    const { rerender } = render(DeviceSettings, { device: d() });
    const kind = () => screen.getByLabelText('Designation kind') as HTMLSelectElement;
    await fireEvent.change(kind(), { target: { value: 'probe_type_other' } });
    await rerender({ device: d() });
    expect(kind().value).toBe('probe_type_other');
    expect(screen.getByText('What this device other-probes.')).toBeTruthy();
  });

  test('offers no designation while no designation type is installed', () => {
    delete types.probe_type;
    render(DeviceSettings, { device: plug(null) });
    expect(screen.queryByRole('form', { name: 'Designation' })).toBeNull();
    expect(screen.queryByLabelText('Designation kind')).toBeNull();
    expect(screen.getByRole('button', { name: 'Hide device' })).toBeTruthy();
  });
});

// docs/specs/designation-kinds.md, Behaviors 13 to 15.
describe('kinded designations', () => {
  // In the server's order, by name.
  const kinds = [
    { id: 'fan', name: 'Fan', used_by: 1 },
    { id: 'light', name: 'Light', used_by: 0 },
  ];
  const lamp: ProbeKindedDesignation = {
    kind: 'probe_kinded',
    device_kind: 'light',
    name: 'Porch light',
    source: 'state',
  };
  const kindList = () => screen.getByLabelText('Designation kind') as HTMLSelectElement;
  const offered = () => [...kindList().options].map((o) => [o.value, o.textContent]);

  beforeEach(() => {
    types.probe_kinded = probeKinded;
    app.kinds = kinds;
  });

  test('offers a kinded type once per kind, by name, after the other types', () => {
    render(DeviceSettings, { device: plug(null) });
    expect(offered()).toEqual([
      ['probe_type', 'Probe type'],
      ['probe_kinded:fan', 'Fan'],
      ['probe_kinded:light', 'Light'],
    ]);
  });

  test("a kind picked shows its type's hint, and saving sends its device_kind", async () => {
    render(DeviceSettings, { device: plug(null) });
    await fireEvent.change(kindList(), { target: { value: 'probe_kinded:light' } });
    expect(screen.getByText('What kind of probe this device is.')).toBeTruthy();
    await fireEvent.input(field('Probe name'), { target: { value: 'Porch light' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save designation' }));
    await settle();
    expect(sent.at(-1)?.body).toEqual({
      designation: {
        kind: 'probe_kinded',
        name: 'Porch light',
        source: 'state',
        device_kind: 'light',
      },
    });
  });

  test('preselects a stored kind, and a change of kind sends the new one', async () => {
    render(DeviceSettings, { device: plug(lamp) });
    expect(kindList().value).toBe('probe_kinded:light');
    expect(field('Probe name').value).toBe('Porch light');
    await fireEvent.change(kindList(), { target: { value: 'probe_kinded:fan' } });
    await fireEvent.input(field('Probe name'), { target: { value: 'Vent' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save designation' }));
    await settle();
    expect(sent.at(-1)?.body).toEqual({
      designation: { kind: 'probe_kinded', name: 'Vent', source: 'state', device_kind: 'fan' },
    });
  });

  test('a stored kind no longer in the list is offered by its id', () => {
    render(DeviceSettings, { device: plug({ ...lamp, device_kind: 'gone' }) });
    expect(kindList().value).toBe('probe_kinded:gone');
    expect(kindList().selectedOptions[0]!.textContent).toBe('gone');
  });

  test('while no kind exists and no other type applies, points at the Admin page', () => {
    delete types.probe_type;
    app.kinds = [];
    render(DeviceSettings, { device: plug(null) });
    expect(screen.queryByLabelText('Designation kind')).toBeNull();
    expect(
      screen.getByText('Add a device kind on the Admin page to give this device one.'),
    ).toBeTruthy();
  });

  // Kinds change under an edit when another admin adds or removes one.
  describe('while kinds change under an edit', () => {
    const only = () => {
      delete types.probe_type;
      return plug(null);
    };

    test('a kind added before the one picked keeps the pick and the fields', async () => {
      app.kinds = [{ id: 'light', name: 'Light', used_by: 0 }];
      const { rerender } = render(DeviceSettings, { device: only() });
      await fireEvent.input(field('Probe name'), { target: { value: 'Porch light' } });
      app.kinds = [{ id: 'fan', name: 'Fan', used_by: 0 }, ...app.kinds];
      await rerender({ device: only() });
      expect(kindList().value).toBe('probe_kinded:light');
      expect(field('Probe name').value).toBe('Porch light');
    });

    test('the kind picked, removed meanwhile, falls back to the first option', async () => {
      const { rerender } = render(DeviceSettings, { device: only() });
      await fireEvent.change(kindList(), { target: { value: 'probe_kinded:light' } });
      app.kinds = [{ id: 'fan', name: 'Fan', used_by: 1 }];
      await rerender({ device: only() });
      expect(kindList().value).toBe('probe_kinded:fan');
      expect(screen.getByRole('button', { name: 'Save designation' })).toBeTruthy();
    });
  });

  test('another kind of the same type keeps the fields typed', async () => {
    render(DeviceSettings, { device: plug(null) });
    await fireEvent.change(kindList(), { target: { value: 'probe_kinded:light' } });
    await fireEvent.input(field('Probe name'), { target: { value: 'Porch light' } });
    await fireEvent.change(kindList(), { target: { value: 'probe_kinded:fan' } });
    expect(field('Probe name').value).toBe('Porch light');
  });

  test('without kinds, the other types are offered as before', () => {
    app.kinds = [];
    render(DeviceSettings, { device: plug(null) });
    expect(offered()).toEqual([['probe_type', 'Probe type']]);
    expect(
      screen.queryByText('Add a device kind on the Admin page to give this device one.'),
    ).toBeNull();
  });
});

describe('hiding', () => {
  test('from the device page goes home with a notice and focuses the main content', async () => {
    const main = document.body.appendChild(document.createElement('main'));
    main.id = 'content';
    main.tabIndex = -1;
    const go = vi.spyOn(router, 'go').mockImplementation(() => {});
    try {
      render(DeviceSettings, { device: plug(null) });
      await fireEvent.click(screen.getByRole('button', { name: 'Hide device' }));
      await fireEvent.click(
        within(screen.getByRole('dialog')).getByRole('button', { name: 'Hide' }),
      );
      await settle();
      expect(sent.at(-1)).toEqual({
        method: 'PATCH',
        path: '/devices/0xplug/settings',
        body: { hidden: true },
      });
      expect(go).toHaveBeenCalledWith('/');
      expect(app.notice).toEqual({
        path: '/',
        text: 'Heater outlet is hidden. Unhide it from Devices.',
      });
      expect(document.activeElement).toBe(main);
    } finally {
      main.remove();
      go.mockRestore();
    }
  });

  test('with a callback, calls it with the label instead of leaving the page', async () => {
    const go = vi.spyOn(router, 'go').mockImplementation(() => {});
    const onhidden = vi.fn();
    app.notice = null;
    try {
      render(DeviceSettings, { device: plug(null), onhidden });
      await fireEvent.click(screen.getByRole('button', { name: 'Hide device' }));
      await fireEvent.click(
        within(screen.getByRole('dialog')).getByRole('button', { name: 'Hide' }),
      );
      await settle();
      expect(onhidden).toHaveBeenCalledWith('Heater outlet');
      expect(go).not.toHaveBeenCalled();
      expect(app.notice).toBeNull();
    } finally {
      go.mockRestore();
    }
  });
});

// ---------------------------------------------------------------- the card (card-properties.md)
describe('card', () => {
  const props: Property[] = [
    { ...prop('state', 'binary'), access: 7 },
    prop('power', 'numeric', 'W'),
    prop('energy', 'numeric', 'kWh'),
    { ...prop('led', 'numeric'), access: 7, category: 'config', label: 'Brightness' },
    { ...prop('brightness', 'numeric'), label: 'Brightness' },
    prop('note', 'text'),
    { ...prop('identify', 'numeric'), access: 2 },
  ];
  const device = (card: string[] | null, state: Record<string, unknown> = {}): Device => ({
    ...plug(null),
    properties: props,
    state,
    card_properties: card,
    stored_label: null,
  });
  const group = () => within(screen.getByRole('group', { name: 'Card' }));
  const list = (n: number) => group().getByLabelText(`Reading ${n}`) as HTMLSelectElement;
  const choose = async (n: number, value: string) =>
    fireEvent.change(list(n), { target: { value } });
  const saveCard = async () => {
    await fireEvent.click(group().getByRole('button', { name: 'Save card' }));
    await settle();
  };

  test('automatic shows no lists, and saving it sends null', async () => {
    render(DeviceSettings, { device: device(['power']) });
    await fireEvent.click(group().getByLabelText('Automatic'));
    expect(group().queryByLabelText('Reading 1')).toBeNull();
    await saveCard();
    expect(sent.at(-1)).toEqual({
      method: 'PATCH',
      path: '/devices/0xplug/settings',
      body: { card_properties: null },
    });
    expect(screen.getByRole('status').textContent).toContain('Card saved.');
  });

  test('null starts on Automatic; Choose starts from the readings the card shows', async () => {
    render(DeviceSettings, { device: device(null, { state: 'ON', power: 5 }) });
    expect((group().getByLabelText('Automatic') as HTMLInputElement).checked).toBe(true);
    expect(group().queryByLabelText('Reading 1')).toBeNull();
    await fireEvent.click(group().getByLabelText('Choose'));
    expect([1, 2, 3, 4].map((n) => list(n).value)).toEqual(['state', 'power', '', '']);
  });

  test('each list offers None and the eligible readings by label', () => {
    render(DeviceSettings, { device: device(['power']) });
    expect([...list(1).options].map((o) => [o.value, o.textContent])).toEqual([
      ['', 'None'],
      ['brightness', 'Brightness (brightness)'],
      ['led', 'Brightness (led)'],
      ['energy', 'Energy'],
      ['power', 'Power'],
      ['state', 'State'],
    ]);
  });

  test('saving sends the chosen readings in order, skipping None', async () => {
    render(DeviceSettings, { device: device(['power']) });
    await choose(1, 'state');
    await choose(2, '');
    await choose(3, 'energy');
    await saveCard();
    expect(sent.at(-1)!.body).toEqual({ card_properties: ['state', 'energy'] });
  });

  test('Choose after Automatic keeps the stored list', async () => {
    render(DeviceSettings, { device: device(['energy', 'power'], { state: 'ON' }) });
    await fireEvent.click(group().getByLabelText('Automatic'));
    await fireEvent.click(group().getByLabelText('Choose'));
    expect([1, 2, 3, 4].map((n) => list(n).value)).toEqual(['energy', 'power', '', '']);
  });

  test('nothing chosen, or one reading twice, is refused in the form', async () => {
    render(DeviceSettings, { device: device(['power']) });
    await choose(1, '');
    await saveCard();
    expect(group().getByRole('alert').textContent).toBe(
      'Choose at least one reading, or Automatic.',
    );
    await choose(1, 'power');
    await choose(2, 'power');
    await saveCard();
    expect(group().getByRole('alert').textContent).toBe('Each reading can be chosen once.');
    expect(sent).toEqual([]);
  });

  test('a stored reading no longer available is shown and kept on save', async () => {
    render(DeviceSettings, { device: device(['gone', 'power']) });
    expect(list(1).value).toBe('gone');
    expect(list(1).selectedOptions[0]!.textContent).toBe('gone (not available now)');
    await saveCard();
    expect(sent.at(-1)!.body).toEqual({ card_properties: ['gone', 'power'] });
  });

  test('a refusal shows in the group and keeps the choice', async () => {
    refusals.push(new Error('card_properties: energy cannot be shown'));
    render(DeviceSettings, { device: device(['power']) });
    await choose(2, 'energy');
    await saveCard();
    expect(group().getByRole('alert').textContent).toContain('energy cannot be shown');
    expect(list(2).value).toBe('energy');
  });

  test('a reload keeps a choice in progress until the stored list changes', async () => {
    const { rerender } = render(DeviceSettings, { device: device(['power']) });
    await choose(2, 'energy');
    await rerender({ device: device(['power'], { power: 7 }) });
    expect(list(2).value).toBe('energy');
    await rerender({ device: device(['state']) });
    expect([list(1).value, list(2).value]).toEqual(['state', '']);
  });
});

// ---------------------------------------------------------------- the label (device-labels.md)
describe('label', () => {
  const labelled = (stored: string | null): Device => ({
    ...plug(null),
    label: stored ?? 'greenhouse_plug',
    stored_label: stored,
  });
  const save = async () => {
    await fireEvent.click(screen.getByRole('button', { name: 'Save label' }));
    await settle();
  };

  test('shows the stored label, empty for none, with the friendly name in its hint', () => {
    render(DeviceSettings, { device: labelled(null) });
    expect(field('Label').value).toBe('');
    expect(field('Label').placeholder).toBe('greenhouse_plug');
    expect(screen.getByText(/Blank shows its friendly name/).textContent).toBe(
      'Blank shows its friendly name, greenhouse_plug.',
    );
  });

  test('saves the trimmed label, and null when blank', async () => {
    render(DeviceSettings, { device: labelled('Heater outlet') });
    expect(field('Label').value).toBe('Heater outlet');
    await fireEvent.input(field('Label'), { target: { value: '  Space heater ' } });
    await save();
    expect(sent.at(-1)).toEqual({
      method: 'PATCH',
      path: '/devices/0xplug/settings',
      body: { label: 'Space heater' },
    });
    expect(screen.getByRole('status').textContent).toContain('Label saved.');
    await fireEvent.input(field('Label'), { target: { value: '   ' } });
    await save();
    expect(sent.at(-1)!.body).toEqual({ label: null });
  });

  test('a refusal shows under the field and keeps the edit', async () => {
    refusals.push(new Error('label: must not contain control characters'));
    render(DeviceSettings, { device: labelled(null) });
    await fireEvent.input(field('Label'), { target: { value: 'Bad' } });
    await save();
    const alert = document.getElementById('label-error')!;
    expect(alert.getAttribute('role')).toBe('alert');
    expect(alert.textContent).toContain('control characters');
    expect(field('Label').getAttribute('aria-describedby')).toContain('label-error');
    expect(field('Label').value).toBe('Bad');
  });

  test('a reload keeps an edit in progress until the stored label changes', async () => {
    const { rerender } = render(DeviceSettings, { device: labelled('Heater outlet') });
    await fireEvent.input(field('Label'), { target: { value: 'Pump' } });
    await rerender({ device: labelled('Heater outlet') });
    expect(field('Label').value).toBe('Pump');
    await rerender({ device: labelled('Fan') });
    expect(field('Label').value).toBe('Fan');
  });
});
