// SPDX-License-Identifier: Apache-2.0
import { ApiError } from './api';
import { label } from './format';
import type { Device, Property } from './types';

/** Properties a chart line can draw: numeric only (docs/specs/chart-panel.md). */
export function lineProperties(d: Device): Property[] {
  return d.properties.filter((p) => p.type === 'numeric');
}

/** Properties a designation can follow: numeric or binary. */
export function designationProperties(d: Device): Property[] {
  return d.properties.filter((p) => p.type === 'numeric' || p.type === 'binary');
}

const byLabel = (a: Device, b: Device) => a.label.localeCompare(b.label);

/** Devices a chart line can draw from: listed devices with a numeric property. */
export function lineDevices(all: Device[]): Device[] {
  return all.filter((d) => d.in_catalog && lineProperties(d).length).sort(byLabel);
}

/** Devices a chart can shade: listed devices that carry a designation. */
export function shadeDevices(all: Device[]): Device[] {
  return all.filter((d) => d.in_catalog && d.designation).sort(byLabel);
}

/** A property's option text: its label, and its unit when it has one. */
export function propertyText(p: Property): string {
  const name = label(p, p.property);
  return p.unit ? `${name} (${p.unit})` : name;
}

/** What the API refused, naming the field when the refusal came from request validation. */
export function refusal(e: unknown): string {
  if (!(e instanceof ApiError)) return String(e);
  const errors = (e.body as { errors?: { loc: unknown[]; msg: string }[] } | null)?.errors;
  if (!errors?.length) return e.detail;
  return errors.map((x) => `${x.loc.slice(1).join('.')}: ${x.msg}`).join('; ');
}
