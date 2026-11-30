// SPDX-License-Identifier: Apache-2.0
import { ApiError } from './api';
import { label } from './format';
import type { Property } from './types';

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
