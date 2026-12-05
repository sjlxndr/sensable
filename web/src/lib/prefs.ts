// SPDX-License-Identifier: Apache-2.0
import { send } from './api';
import { app } from './state.svelte';
import type { Prefs, PrefsPatch } from './types';

/**
 * Shows `patch` at once and saves it, only the keys that changed, so a save from a page loaded
 * earlier undoes nothing changed since elsewhere (docs/specs/user-prefs.md, rule 1). The answer
 * is not applied: one arriving after a later change would undo it. A failed save leaves the
 * change shown and throws the API's error.
 */
export async function savePrefs(patch: PrefsPatch): Promise<void> {
  if (app.me) {
    const p = app.me.prefs;
    app.me.prefs = {
      ...p,
      ...patch,
      push: { ...p.push, ...patch.push },
      display: { ...p.display, ...patch.display },
    };
  }
  await send<Prefs>('PATCH', '/me/preferences', patch);
}
