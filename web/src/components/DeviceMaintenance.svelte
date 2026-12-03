<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { Device } from '../lib/types';

  let { device }: { device: Device } = $props();
</script>

<p>{device.id}</p>
