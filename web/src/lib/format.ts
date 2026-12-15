// SPDX-License-Identifier: Apache-2.0
import type { Clock, Device, Property } from './types';

export type TempUnit = 'celsius' | 'fahrenheit';

export function convert(value: number, unit: string | null | undefined, temp: TempUnit) {
  if (unit === '°C' && temp === 'fahrenheit') return { value: (value * 9) / 5 + 32, unit: '°F' };
  return { value, unit: unit ?? '' };
}

/** Convert only the unit label (e.g. for chart axes). */
export const displayUnit = (unit: string | null | undefined, temp: TempUnit) =>
  unit === '°C' && temp === 'fahrenheit' ? '°F' : (unit ?? '');

export function formatNumber(v: number, unit: string): string {
  const abs = Math.abs(v);
  const digits = unit === '°C' || unit === '°F' ? 1 : abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function formatValue(p: Property | undefined, raw: unknown, temp: TempUnit): string {
  if (raw === null || raw === undefined) return '—';
  if (typeof raw === 'number') {
    const c = convert(raw, p?.unit, temp);
    const unit = c.unit === 'lqi' ? '' : c.unit;
    return `${formatNumber(c.value, c.unit)}${unit ? (unit === '%' ? '%' : ` ${unit}`) : ''}`;
  }
  if (typeof raw === 'boolean') return raw ? 'Yes' : 'No';
  if (typeof raw === 'string') return raw;
  return JSON.stringify(raw);
}

export function label(p: Property | undefined, key: string): string {
  if (p?.label) return p.label;
  const s = (p?.name ?? key).replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

const PRIMARY_ORDER = ['temperature', 'humidity', 'state', 'power', 'soil_moisture', 'co2'];

/** Whether a card may show the property: published, and a numeric, binary or enum value. */
export function cardEligible(p: Property): boolean {
  return Boolean(p.access & 1) && ['numeric', 'binary', 'enum'].includes(p.type);
}

/** What a device's card shows: its chosen readings that it can show now, or the automatic four. */
export function cardProperties(d: Device): Property[] {
  if (d.card_properties === null) return primaryProperties(d).slice(0, 4);
  const byName = new Map(d.properties.map((p) => [p.property, p]));
  return d.card_properties
    .map((n) => byName.get(n))
    .filter((p): p is Property => p !== undefined && cardEligible(p));
}

/** A device's measurements, most important first, whether or not it has reported them:
 * published, not config, diagnostic or derived. */
export function rankedMeasurements(d: Device): Property[] {
  const props = d.properties.filter(
    (p) => cardEligible(p) && !p.diagnostic && !p.derived && p.category !== 'config',
  );
  const rank = (p: Property) => {
    const i = PRIMARY_ORDER.indexOf(p.property);
    return i === -1 ? 100 : i;
  };
  return props.sort((a, b) => rank(a) - rank(b) || a.property.localeCompare(b.property));
}

/** Measurements worth showing on a card: the ranked ones the device has reported. */
export function primaryProperties(d: Device): Property[] {
  return rankedMeasurements(d).filter((p) => d.state[p.property] !== undefined);
}

const HUMIDITY_MEASURES = ['dew_point', 'absolute_humidity'];

/**
 * The device page's history charts, in order: one per property, except that when both derived
 * humidity measures are present they share one chart, placed where the first of them is.
 */
export function historyCharts(props: Property[]): { key: string; properties: Property[] }[] {
  const measures = HUMIDITY_MEASURES.map((k) => props.find((p) => p.property === k && p.derived));
  const shared = measures.every((p) => p) ? (measures as Property[]) : [];
  const out: { key: string; properties: Property[] }[] = [];
  for (const p of props) {
    if (!shared.includes(p)) out.push({ key: p.property, properties: [p] });
    else if (!out.some((c) => c.properties === shared))
      out.push({ key: shared[0]!.property, properties: shared });
  }
  return out;
}

/** Payload keys that no exposes entry describes: shown raw (graceful degradation). */
export function extraState(d: Device): [string, unknown][] {
  const known = new Set(d.properties.map((p) => p.property));
  return Object.entries(d.state).filter(([k]) => !known.has(k));
}

export function linkQuality(
  lqi: unknown,
): { text: string; level: 'good' | 'fair' | 'poor' } | null {
  if (typeof lqi !== 'number') return null;
  // Zigbee2MQTT guidance used in docs/hardware-day.md: >80 solid, <30 needs routing work.
  if (lqi > 80) return { text: `${lqi}`, level: 'good' };
  if (lqi >= 30) return { text: `${lqi}`, level: 'fair' };
  return { text: `${lqi}`, level: 'poor' };
}

const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });

export function ago(iso: string | null, now: number = Date.now()): string {
  if (!iso) return 'never';
  const s = Math.round((new Date(iso).getTime() - now) / 1000);
  const abs = Math.abs(s);
  if (abs < 45) return 'just now';
  if (abs < 3600) return rtf.format(Math.round(s / 60), 'minute');
  if (abs < 86400) return rtf.format(Math.round(s / 3600), 'hour');
  return rtf.format(Math.round(s / 86400), 'day');
}

/** `iso` as a date and time in `tz`, on `clock` (null: the locale's own). */
export function dateTime(iso: string, tz?: string, clock: Clock | null = null, locale?: string) {
  return new Date(iso).toLocaleString(locale, {
    timeZone: tz,
    dateStyle: 'medium',
    timeStyle: 'short',
    ...(clock ? { hourCycle: clock === '24h' ? 'h23' : 'h12' } : {}),
  });
}
