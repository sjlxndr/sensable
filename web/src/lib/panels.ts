// SPDX-License-Identifier: Apache-2.0
// Panel kinds and the component that draws each (docs/specs/panels.md).
import type { Component } from 'svelte';
import Cycles from '../components/Cycles.svelte';
import type { Device, Panel } from './types';

export const PANELS: Record<
  Panel['kind'],
  Component<{ device: Device; panel: Panel; hours: number }>
> = { cycles: Cycles };
