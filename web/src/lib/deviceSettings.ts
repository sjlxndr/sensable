// SPDX-License-Identifier: Apache-2.0
import { ApiError } from './api';
import { label } from './format';
import type { Device, Property } from './types';

/** Properties a cycles panel can follow: numeric or binary (docs/specs/location-panels.md). */
export function panelProperties(d: Device): Property[] {
  return d.properties.filter((p) => p.type === 'numeric' || p.type === 'binary');
}

/** Properties a compare series can show: numeric only. */
export function compareProperties(d: Device): Property[] {
  return d.properties.filter((p) => p.type === 'numeric');
}

/** Devices a cycles panel can follow: listed devices with a numeric or binary property. */
export function panelDevices(all: Device[]): Device[] {
  return all
    .filter((d) => d.in_catalog && panelProperties(d).length)
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** Devices a panel on `self` can compare with: the other listed devices with a numeric property. */
export function compareDevices(all: Device[], self: string): Device[] {
  return all
    .filter((d) => d.id !== self && d.in_catalog && compareProperties(d).length)
    .sort((a, b) => a.label.localeCompare(b.label));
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
