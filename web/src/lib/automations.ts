// SPDX-License-Identifier: Apache-2.0
// Rules that switch a device's on/off property from sensor readings (docs/specs/automations.md).
import { convert, formatNumber, label, rankedMeasurements, type TempUnit } from './format';
import type { Clock, Device, Property } from './types';

export type OnOff = 'on' | 'off';

export interface AutomationRule {
  id: number;
  sensor: string;
  property: string;
  op: 'below' | 'above';
  value: number;
  hold: number;
  set: OnOff;
}

export interface AutomationStatus {
  reason: 'rule' | 'fallback' | 'winner' | 'idle' | 'paused' | 'control_off';
  value: OnOff | null;
  rule: number | null;
  sensor: string | null;
  since: string | null;
}

export interface Automation {
  property: string;
  winner: OnOff;
  fallback: OnOff;
  pause_for: number;
  paused_until: string | null;
  rules: AutomationRule[];
  status: AutomationStatus;
}

/** What the form edits: values in the viewer's unit, durations in minutes. */
export interface RuleDraft {
  sensor: string;
  property: string;
  op: 'below' | 'above';
  value: number | null;
  hold: number;
  set: OnOff;
}

export interface Draft {
  winner: OnOff;
  fallback: OnOff;
  pause_for: number;
  rules: RuleDraft[];
}

export interface Display {
  devices: Record<string, Device>;
  temp: TempUnit;
  tz?: string;
  clock: Clock | null;
  locale?: string;
}

/** The device's properties that rules can set: the on/off controls the Control section shows. */
export function outputCandidates(d: Device): Property[] {
  return d.properties.filter(
    (p) =>
      p.writable &&
      p.type === 'binary' &&
      !p.category &&
      p.value_on !== undefined &&
      p.value_on !== null &&
      p.value_off !== undefined &&
      p.value_off !== null,
  );
}

/** Devices with a numeric property, by label. A removed one is listed too, and the server
 * refuses a rule on it. */
export function sensors(devices: Record<string, Device>): Device[] {
  return Object.values(devices)
    .filter((d) => numericProperties(d).length)
    .sort((a, b) => a.label.localeCompare(b.label));
}

export function numericProperties(d: Device | undefined): Property[] {
  return (d?.properties ?? []).filter((p) => p.type === 'numeric');
}

/** The reading a new rule on the sensor starts on, and its sentence leaves unnamed: its first
 * numeric measurement in `rankedMeasurements` order, else its first numeric property. */
export function mainReading(d: Device | undefined): string {
  const ranked = d && rankedMeasurements(d).find((p) => p.type === 'numeric');
  return (ranked ?? numericProperties(d)[0])?.property ?? '';
}

function sensorProperty(r: { sensor: string; property: string }, devices: Record<string, Device>) {
  return devices[r.sensor]?.properties.find((p) => p.property === r.property);
}

function sensorName(id: string, devices: Record<string, Device>): string {
  return devices[id]?.label ?? id;
}

const word = (v: OnOff) => (v === 'on' ? 'On' : 'Off');

function time(iso: string, show: Display): string {
  return new Date(iso).toLocaleTimeString(show.locale, {
    timeZone: show.tz,
    timeStyle: 'short',
    ...(show.clock ? { hourCycle: show.clock === '24h' ? 'h23' : 'h12' } : {}),
  });
}

function minutes(seconds: number): string {
  const m = Math.round(seconds / 60);
  if (m % 60 === 0 && m >= 60) return `${m / 60} h`;
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
}

/** The rule's value in the viewer's unit, with the unit. */
function shownValue(r: AutomationRule, show: Display): string {
  const p = sensorProperty(r, show.devices);
  const c = convert(r.value, p?.unit, show.temp);
  return `${formatNumber(c.value, c.unit)}${c.unit ? ` ${c.unit}` : ''}`;
}

/** "Thermometer Lower below 55 °F": the sensor, and the property when it is not its main one. */
function condition(r: AutomationRule, show: Display): string {
  const p = sensorProperty(r, show.devices);
  const what =
    mainReading(show.devices[r.sensor]) === r.property
      ? sensorName(r.sensor, show.devices)
      : `${sensorName(r.sensor, show.devices)} ${label(p, r.property).toLowerCase()}`;
  return `${what} ${r.op} ${shownValue(r, show)}`;
}

export function ruleSentence(r: AutomationRule, show: Display): string {
  const hold = r.hold ? ` for ${minutes(r.hold)}` : '';
  return `${word(r.set)} when ${condition(r, show)}${hold}`;
}

export function statusSentence(a: Automation, show: Display): string {
  const s = a.status;
  const since = s.since ? ` since ${time(s.since, show)}` : '';
  switch (s.reason) {
    case 'control_off':
      return 'Device control is off';
    case 'paused':
      return a.paused_until ? `Paused until ${time(a.paused_until, show)}` : 'Paused';
    case 'idle':
      return 'No rule holds';
    case 'fallback':
      return `At its fallback, ${s.value}: ${sensorName(s.sensor ?? '', show.devices)} is quiet`;
    case 'winner':
      return `${word(s.value ?? a.winner)}: its rules disagree, and ${s.value} wins${since}`;
    case 'rule': {
      const r = a.rules.find((x) => x.id === s.rule);
      return r
        ? `${word(r.set)}: ${condition(r, show)}${since}`
        : `${word(s.value ?? 'on')}${since}`;
    }
  }
}

function toShown(v: number, unit: string | null | undefined, temp: TempUnit): number {
  return Math.round(convert(v, unit, temp).value * 100) / 100;
}

function toStored(v: number, unit: string | null | undefined, temp: TempUnit): number {
  return unit === '°C' && temp === 'fahrenheit' ? ((v - 32) * 5) / 9 : v;
}

export function draftOf(a: Automation | undefined, show: Display): Draft {
  if (!a) return { winner: 'off', fallback: 'off', pause_for: 60, rules: [] };
  return {
    winner: a.winner,
    fallback: a.fallback,
    pause_for: Math.round(a.pause_for / 60),
    rules: a.rules.map((r) => ({
      sensor: r.sensor,
      property: r.property,
      op: r.op,
      value: toShown(r.value, sensorProperty(r, show.devices)?.unit, show.temp),
      hold: Math.round(r.hold / 60),
      set: r.set,
    })),
  };
}

/** The `PUT` body for a draft: values back in the property's unit, durations in seconds. */
export function bodyOf(d: Draft, show: Display) {
  return {
    winner: d.winner,
    fallback: d.fallback,
    pause_for: d.pause_for * 60,
    rules: d.rules.map((r) => ({
      sensor: r.sensor,
      property: r.property,
      op: r.op,
      value: toStored(r.value ?? NaN, sensorProperty(r, show.devices)?.unit, show.temp),
      hold: r.hold * 60,
      set: r.set,
    })),
  };
}
