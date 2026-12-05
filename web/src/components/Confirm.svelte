<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { Snippet } from 'svelte';

  let {
    id,
    title,
    action,
    onconfirm,
    oncancel,
    children,
  }: {
    id: string;
    title: string;
    /** The confirming button's text; without it the dialog only informs, with a Close button. */
    action?: string;
    onconfirm?: () => void;
    /** Called when the dialog closes without the action. */
    oncancel?: () => void;
    children?: Snippet;
  } = $props();

  let dialog = $state<HTMLDialogElement>();
  let cancel = $state<HTMLButtonElement>();
  let opener: HTMLElement | null = null;
  let acted = false;

  /** Opens the dialog with Cancel focused, not the action, and remembers what opened it. */
  export function open(): void {
    opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    acted = false;
    dialog?.showModal();
    cancel?.focus();
  }

  function confirm(): void {
    acted = true;
    // Close first: the page behind a modal is inert, so its status and alert would go unheard.
    dialog?.close();
    onconfirm?.();
  }

  function closed(): void {
    if (acted) return;
    opener?.focus();
    oncancel?.();
  }
</script>

<dialog bind:this={dialog} aria-labelledby="{id}-heading" onclose={closed}>
  <h3 id="{id}-heading">{title}</h3>
  {@render children?.()}
  <div class="row">
    {#if action}<button class="primary" onclick={confirm}>{action}</button>{/if}
    <button bind:this={cancel} onclick={() => dialog?.close()}>
      {action ? 'Cancel' : 'Close'}
    </button>
  </div>
</dialog>

<style>
  dialog {
    max-width: 32rem;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    color: var(--text);
  }
  dialog::backdrop {
    background: rgba(0, 0, 0, 0.4);
  }
</style>
