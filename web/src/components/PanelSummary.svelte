<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { onDestroy, untrack } from 'svelte';
  import { ApiError, get } from '../lib/api';
  import { summaryLine, type SummaryState } from '../lib/locationPanels';
  import { app } from '../lib/state.svelte';
  import type { Panel, PanelSummary } from '../lib/types';

  let { panel }: { panel: Panel } = $props();

  const RELOAD_MS = 30_000;

  let loaded = $state<SummaryState>({ state: 'loading' });
  let loadedAt = 0;
  let pending: ReturnType<typeof setTimeout> | null = null;
  let seq = 0;

  const id = $derived(panel.id);
  const available = $derived(panel.available);
  const device = $derived(panel.settings?.device ?? null);
  const shown = $derived<SummaryState>(available ? loaded : { state: 'unavailable' });
  const text = $derived(
    summaryLine(panel.title, shown, new Date(app.now), app.site?.timezone ?? 'UTC'),
  );

  async function load(): Promise<void> {
    const n = ++seq;
    loadedAt = Date.now();
    try {
      const summary = await get<PanelSummary>(`/panels/${encodeURIComponent(id)}/summary`);
      if (n === seq) loaded = { state: 'loaded', summary };
    } catch (e) {
      // The device went unavailable after the panel list was read.
      if (n === seq)
        loaded = { state: e instanceof ApiError && e.status === 404 ? 'unavailable' : 'failed' };
    }
  }

  // Reload whenever the panel list is reloaded, which a `site` event does, and on reconnect.
  $effect(() => {
    void app.panels;
    void app.resyncs;
    if (untrack(() => available)) void load();
  });

  // Live readings from the panel's device move the summary on, at most every 30 s. The event
  // already current when the page opened is not a new reading.
  const seen = untrack(() => app.lastEvent);
  $effect(() => {
    void app.tick;
    const ev = app.lastEvent;
    if (!ev || ev === seen || ev.device !== device || !available || pending) return;
    const wait = Math.max(0, loadedAt + RELOAD_MS - Date.now());
    pending = setTimeout(() => {
      pending = null;
      void load();
    }, wait);
  });

  onDestroy(() => {
    if (pending) clearTimeout(pending);
  });
</script>

<a href="/locations/{encodeURIComponent(panel.location_id)}#panel-{encodeURIComponent(panel.id)}">
  {text}
</a>
