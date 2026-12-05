<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { ApiError } from '../lib/api';
  import { savePrefs } from '../lib/prefs';
  import { RANGES } from '../lib/ranges';
  import { app } from '../lib/state.svelte';

  // The range is the user's: a pick shows at once and is saved for every page and browser
  // (docs/specs/user-prefs.md, rule 6). A failed save leaves the pick on the page.
  let status = $state('');

  async function pick(h: number): Promise<void> {
    if (!app.me) return;
    app.me.prefs.display.range_hours = h;
    try {
      await savePrefs({ display: { range_hours: h } });
      status = '';
    } catch (e) {
      status = `Range not saved: ${e instanceof ApiError ? e.detail : String(e)}`;
    }
  }
</script>

<div class="row">
  <div class="row" role="group" aria-label="Time range">
    {#each RANGES as r (r.h)}
      <button
        aria-pressed={app.rangeHours === r.h}
        class:primary={app.rangeHours === r.h}
        onclick={() => pick(r.h)}
      >
        {r.label}
      </button>
    {/each}
  </div>
  <p class="small" role="status">{status}</p>
</div>
