// SPDX-License-Identifier: Apache-2.0
// Panel kinds and the component that draws each (docs/specs/panels.md).
import type { Component } from 'svelte';
import ChartPanel from '../components/ChartPanel.svelte';
import type { ShownPanel } from './locationPanels';
import type { Panel } from './types';

export const PANELS: Record<Panel['kind'], Component<{ panel: ShownPanel; hours: number }>> = {
  chart: ChartPanel,
};
