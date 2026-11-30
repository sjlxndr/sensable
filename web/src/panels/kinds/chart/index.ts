// SPDX-License-Identifier: Apache-2.0
// The chart panel kind (docs/specs/chart-panel.md).
import { definePanelKind } from '../../kind';
import './chart.css';
import Fields from './Fields.svelte';
import Full from './Full.svelte';
import { edit, empty, write, type ChartWorking } from './working';

export default definePanelKind<ChartWorking>({
  kind: 'chart',
  label: 'Chart',
  Full,
  Fields,
  empty,
  edit,
  write,
});
