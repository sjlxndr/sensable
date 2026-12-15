// SPDX-License-Identifier: Apache-2.0
// The running designation type, offered once per device kind an admin makes
// (docs/specs/designation-kinds.md). `label` and `term` show only where no kind's name is at hand.
import { defineDesignationType } from '../../kind';
import type { ThresholdWorking } from '../../threshold';
import Fields from './Fields.svelte';
import { applies, describe, edit, empty, write } from './running';
import type { RunningDesignation } from './types';

export default defineDesignationType<RunningDesignation, ThresholdWorking>({
  kind: 'running',
  label: 'Kind',
  term: 'Kind',
  hint: 'What this device is, named on charts that shade the periods it is on.',
  kinded: true,
  applies,
  Fields,
  empty,
  edit,
  write,
  describe,
});
