<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The deployment's version tag (or commit hash), stamped in the lower-right corner. Sticky and
     outside the main layout (position:fixed); selectable so the ref can be copied for support. -->
<script lang="ts">
  import { resolveBuildRef } from '../lib/build-ref';

  let { ref = resolveBuildRef(import.meta.env.VITE_BUILD_REF) }: { ref?: string } = $props();
</script>

<span class="build-ref">{ref}</span>

<style>
  .build-ref {
    position: fixed;
    right: 6px;
    bottom: 4px;
    z-index: 4;
    color: var(--muted);
    font-size: 0.7rem;
    line-height: 1;
    user-select: text;
  }
  /* Below 900px the main nav is a fixed bar along the bottom (App.svelte); sit above it. */
  @media (max-width: 899px) {
    .build-ref {
      bottom: calc(56px + env(safe-area-inset-bottom));
    }
  }
</style>
