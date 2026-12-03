// SPDX-License-Identifier: Apache-2.0
// What a panel kind's folder exports (docs/specs/kind-add-ons.md, "Web panel kind").
import type { Component } from 'svelte';
import type { ShownPanel } from '../lib/locationPanels';

/** The props core hands a kind's editor fields. */
export interface FieldsProps<W> {
  /** The kind's working settings; the fields edit it in place. */
  working: W;
  /** Whether the panel is being added rather than edited. */
  adding: boolean;
  /** Whether a write is in flight; the fields' own buttons are disabled meanwhile. */
  busy: boolean;
}

/**
 * A panel kind whose editor works on settings of type `W`. `web/src/panels/kinds/<kind>/index.ts`
 * default-exports one, made with `definePanelKind`.
 */
export interface PanelKindOf<W> {
  /** The panels' `kind`, equal to the folder's name. */
  kind: string;
  /** The editor's kind option. */
  label: string;
  /**
   * What a location or the home page draws for an available panel of this kind; `level` is
   * its title's heading level, 2 when not given.
   */
  Full: Component<{ panel: ShownPanel; hours: number; level?: 2 | 3 }>;
  /** The editor's kind-specific fields; core renders title, location, kind, save and errors. */
  Fields: Component<FieldsProps<W>, Record<string, never>, 'working'>;
  /** Working settings for a new panel. */
  empty(): W;
  /** Working settings from a panel's `settings`, as an admin reads them. */
  edit(settings: unknown): W;
  /** The request body's `settings`. A move sends `write(edit(settings))`. */
  write(working: W): unknown;
}

export type PanelKind = PanelKindOf<unknown>;

/** Erases the kind's own working type, which only its folder reads. */
export function definePanelKind<W>(kind: PanelKindOf<W>): PanelKind {
  return kind as unknown as PanelKind;
}
