// SPDX-License-Identifier: Apache-2.0
import type { Device, Property } from './types';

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

/** A duration as `1 h 5 m`, `3 m 20 s` or `45 s`; `—` when there is none. */
export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—';
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} m ${s % 60} s`;
  return `${Math.floor(m / 60)} h ${m % 60} m`;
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

/** Measurements worth showing on a card: published, not config/diagnostic. */
export function primaryProperties(d: Device): Property[] {
  const props = d.properties.filter(
    (p) =>
      p.access & 1 &&
      !p.diagnostic &&
      !p.derived &&
      p.category !== 'config' &&
      ['numeric', 'binary', 'enum'].includes(p.type) &&
      d.state[p.property] !== undefined,
  );
  const rank = (p: Property) => {
    const i = PRIMARY_ORDER.indexOf(p.property);
    return i === -1 ? 100 : i;
  };
  return props.sort((a, b) => rank(a) - rank(b) || a.property.localeCompare(b.property));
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

export function dateTime(iso: string, tz?: string): string {
  return new Date(iso).toLocaleString(undefined, {
    timeZone: tz,
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}
