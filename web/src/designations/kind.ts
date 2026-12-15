// SPDX-License-Identifier: Apache-2.0
// What a designation type's folder exports (docs/specs/kind-add-ons.md, "Web designation type").
import type { Component } from 'svelte';
import type { TempUnit } from '../lib/format';
import type { Designation, Device } from '../lib/types';

/** The props core hands a type's editor fields. */
export interface DesignationFieldsProps<W> {
  device: Device;
  /** The type's working value; the fields edit it in place. */
  working: W;
  /** The id of core's error banner, while it shows, for the field the error is about. */
  describedby?: string;
}

/**
 * A designation type `D` whose editor works on values of type `W`.
 * `web/src/designations/types/<type>/index.ts` default-exports one, made with
 * `defineDesignationType`.
 */
export interface DesignationTypeOf<D extends Designation, W> {
  /** The designations' `kind`, equal to the folder's name. */
  kind: string;
  /** The editor's kind option. */
  label: string;
  /** The device page's row heading. */
  term: string;
  /** The line under the editor's heading, while this type is picked. */
  hint: string;
  /**
   * Offered once per device kind an admin made; core adds the picked kind's id to what `write`
   * returns as `device_kind`. It must agree with the server type's (docs/specs/designation-kinds.md).
   */
  kinded?: true;
  /**
   * Whether the type can be set on the device. It must agree with the server type's `check`
   * (docs/specs/designation-applies.md).
   */
  applies(device: Device): boolean;
  Fields: Component<DesignationFieldsProps<W>, Record<string, never>, 'working'>;
  /**
   * The working value for a device without a designation. It must survive `JSON.stringify`:
   * core keeps an edit in progress across device-list reloads by comparing its JSON text.
   */
  empty(device: Device): W;
  /** The working value from a stored designation. */
  edit(designation: D): W;
  /** The `PATCH` body's `designation`, `kind` included. */
  write(working: W): unknown;
  /** The device page's row text. */
  describe(device: Device, designation: D, temp: TempUnit): string;
}

export type DesignationType = DesignationTypeOf<Designation, unknown>;

/** Erases the type's own designation and working types, which only its folder reads. */
export function defineDesignationType<D extends Designation, W>(
  type: DesignationTypeOf<D, W>,
): DesignationType {
  return type as unknown as DesignationType;
}
