<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The installed app's icons, drawn here from one picked image (docs/specs/app-icons.md). -->
<script lang="ts">
  import { send } from '../lib/api';
  import { ICONS, base64Of, drawIcons, type IconName } from '../lib/appIcons';
  import { refusal } from '../lib/deviceSettings';
  import { app } from '../lib/state.svelte';
  import type { SiteIcons } from '../lib/types';

  let { icons, themeColor }: { icons: SiteIcons; themeColor: string } = $props();

  // The set in force: from the last reload, or from this group's own save before the reload
  // that follows it arrives.
  let saved = $state<SiteIcons | null>(null);
  const shown = $derived(saved ?? icons);
  let drawn = $state<Record<IconName, string> | null>(null);
  let error = $state<string | null>(null);
  let status = $state('');
  let busy = $state(false);
  let input = $state<HTMLInputElement>();
  // Only the latest pick's drawing is shown, however long an earlier one takes.
  let picked = 0;

  $effect(() => {
    void icons;
    saved = null;
  });

  async function pick(e: Event): Promise<void> {
    const file = (e.currentTarget as HTMLInputElement).files?.[0];
    const pick = ++picked;
    error = null;
    status = '';
    drawn = null;
    if (!file) return;
    let image: ImageBitmap;
    try {
      image = await createImageBitmap(file);
    } catch {
      if (pick === picked) {
        error = 'This browser cannot read that file as an image. Pick a PNG, JPEG or WebP image.';
      }
      return;
    }
    try {
      const made = drawIcons(image, themeColor);
      if (pick === picked) drawn = made;
    } catch {
      if (pick === picked) error = 'This browser could not draw the icons from that image.';
    } finally {
      image.close();
    }
  }

  async function save(): Promise<void> {
    if (!drawn) return;
    busy = true;
    error = null;
    status = '';
    const body = Object.fromEntries(ICONS.map((i) => [i.name, base64Of(drawn![i.name])]));
    try {
      saved = await send<SiteIcons>('PUT', '/site/icons', body);
      drawn = null;
      if (input) input.value = '';
      status = 'App icon saved.';
    } catch (e) {
      error = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }

  async function reset(): Promise<void> {
    busy = true;
    error = null;
    status = '';
    try {
      saved = await send<SiteIcons>('DELETE', '/site/icons');
      drawn = null;
      if (input) input.value = '';
      status = 'The built-in icon is back.';
    } catch (e) {
      error = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }
</script>

<fieldset>
  <legend>App icon</legend>
  <p class="small muted">
    Anyone who can reach {app.appName} can see these icons, signed in or not. Pick one image; the sizes
    are made here, the maskable and Apple ones on the theme color. An installed app shows a change when
    its platform next reads them.
  </p>
  <div class="icons">
    {#each ICONS as icon (icon.name)}
      <img
        src={drawn ? drawn[icon.name] : shown.urls[icon.name]}
        alt={`${drawn ? 'New ' : ''}${icon.label}`}
        width={Math.min(icon.size, 96)}
        height={Math.min(icon.size, 96)}
      />
    {/each}
  </div>
  <p class="small muted">
    {drawn
      ? 'New icon, not saved yet.'
      : shown.source === 'uploaded'
        ? 'An icon an admin set is in force.'
        : 'The built-in icon is in force.'}
  </p>
  <label class="row file">
    Image
    <input
      bind:this={input}
      type="file"
      accept="image/png,image/jpeg,image/webp"
      disabled={busy}
      onchange={pick}
    />
  </label>
  {#if error}<p role="alert">{error}</p>{/if}
  <div class="row">
    <button class="primary" disabled={busy || !drawn} onclick={save}>Save app icon</button>
    {#if shown.source === 'uploaded'}
      <button disabled={busy} onclick={reset}>Use the built-in icon</button>
    {/if}
  </div>
  <p role="status">{status}</p>
</fieldset>

<style>
  fieldset {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
    justify-items: start;
    /* A fieldset is as wide as its widest content by default; a file input is wide. */
    min-width: 0;
  }
  .file {
    max-width: 100%;
  }
  input[type='file'] {
    max-width: 100%;
    min-width: 0;
  }
  .icons {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: end;
  }
  .icons img {
    border: 1px solid var(--border);
    border-radius: 4px;
    background: repeating-conic-gradient(#8884 0 25%, transparent 0 50%) 0 0 / 12px 12px;
  }
  p[role='status']:empty {
    margin: 0;
  }
</style>
