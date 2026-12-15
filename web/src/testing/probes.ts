// SPDX-License-Identifier: Apache-2.0
// Throwaway panel kinds and a designation type for core tests, which never use an installed one
// (docs/specs/kind-add-ons.md, "Tests and checks").
import { defineDesignationType } from '../designations/kind';
import type { Designation } from '../lib/types';
import { definePanelKind } from '../panels/kind';
import ProbeFields from './ProbeFields.svelte';
import ProbeFull from './ProbeFull.svelte';
import ProbeTypeFields from './ProbeTypeFields.svelte';

export interface ProbeWorking {
  value: string;
}

export const probe = definePanelKind<ProbeWorking>({
  kind: 'probe',
  label: 'Probe',
  Full: ProbeFull,
  Fields: ProbeFields,
  empty: () => ({ value: '' }),
  edit: (settings) => ({ value: (settings as { value: string }).value }),
  write: (w) => ({ value: w.value }),
});

export const probeOther = definePanelKind<ProbeWorking>({
  kind: 'probe_other',
  label: 'Other probe',
  Full: ProbeFull,
  Fields: ProbeFields,
  empty: () => ({ value: 'other' }),
  edit: (settings) => ({ value: (settings as { other: string }).other }),
  write: (w) => ({ other: w.value }),
});

export interface ProbeDesignation extends Designation {
  source: string;
}

export interface ProbeTypeWorking {
  name: string;
  source: string;
}

export const probeType = defineDesignationType<ProbeDesignation, ProbeTypeWorking>({
  kind: 'probe_type',
  label: 'Probe type',
  term: 'Probed',
  hint: 'What this device probes.',
  applies: () => true,
  Fields: ProbeTypeFields,
  empty: (device) => ({ name: '', source: device.properties[0]?.property ?? '' }),
  edit: (d) => ({ name: d.name, source: d.source }),
  write: (w) => ({ kind: 'probe_type', name: w.name, source: w.source }),
  describe: (_device, d) => `${d.name} probes ${d.source}`,
});

export const probeTypeOther = defineDesignationType<ProbeDesignation, ProbeTypeWorking>({
  kind: 'probe_type_other',
  label: 'Other probe type',
  term: 'Other probed',
  hint: 'What this device other-probes.',
  applies: (device) => device.properties.some((p) => p.property === 'other'),
  Fields: ProbeTypeFields,
  empty: () => ({ name: '', source: 'other' }),
  edit: (d) => ({ name: d.name, source: d.source }),
  write: (w) => ({ kind: 'probe_type_other', name: w.name, source: w.source }),
  describe: (_device, d) => `${d.name} other-probes ${d.source}`,
});

export interface ProbeKindedDesignation extends ProbeDesignation {
  device_kind: string;
}

/** A kinded type: offered once per device kind (docs/specs/designation-kinds.md). */
export const probeKinded = defineDesignationType<ProbeKindedDesignation, ProbeTypeWorking>({
  kind: 'probe_kinded',
  label: 'Probe kind',
  term: 'Probe kind',
  hint: 'Unused: a kinded option shows core’s hint.',
  kinded: true,
  applies: () => true,
  Fields: ProbeTypeFields,
  empty: (device) => ({ name: '', source: device.properties[0]?.property ?? '' }),
  edit: (d) => ({ name: d.name, source: d.source }),
  write: (w) => ({ kind: 'probe_kinded', name: w.name, source: w.source }),
  describe: (_device, d) => `${d.name} kinded-probes ${d.source}`,
});
