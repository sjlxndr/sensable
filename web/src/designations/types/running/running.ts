// SPDX-License-Identifier: Apache-2.0
// Editing and describing a running designation (docs/specs/designation-kinds.md).
import type { TempUnit } from '../../../lib/format';
import type { Device, Property } from '../../../lib/types';
import { describeThreshold, type ThresholdWorking } from '../../threshold';
import type { RunningDesignation } from './types';

/** The properties a running designation can follow: stored, numeric or binary. */
export function storedProperties(d: Device): Property[] {
  return d.properties.filter((p) => !p.derived && (p.type === 'numeric' || p.type === 'binary'));
}

/** A device that reports a number or an on/off value Sensable stores. */
export function applies(d: Device): boolean {
  return storedProperties(d).length > 0;
}

export function empty(device: Device): ThresholdWorking {
  const choices = storedProperties(device);
  const shown = choices.filter((p) => !p.diagnostic);
  const first =
    shown.find((p) => p.type === 'binary') ?? shown.find((p) => p.type === 'numeric') ?? choices[0];
  return { name: '', property: first?.property ?? '', above: 0 };
}

export function edit(d: RunningDesignation): ThresholdWorking {
  return { name: d.name, property: d.property, above: d.above };
}

export function write(w: ThresholdWorking): unknown {
  return { kind: 'running', name: w.name, property: w.property, above: w.above };
}

export function describe(device: Device, d: RunningDesignation, temp: TempUnit): string {
  return describeThreshold(device, d, temp);
}
