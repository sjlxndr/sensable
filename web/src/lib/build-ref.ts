// SPDX-License-Identifier: Apache-2.0

/**
 * The build reference shown in the UI, from `import.meta.env.VITE_BUILD_REF`: the value the image
 * build stamped in (the deployment's `git describe`), else `"unknown"`. Pure so the fallback is
 * unit-tested; `VersionStamp.svelte` supplies the raw env value.
 */
export function resolveBuildRef(raw?: string): string {
  return raw?.trim() || 'unknown';
}
