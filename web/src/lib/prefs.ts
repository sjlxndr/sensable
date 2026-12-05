// SPDX-License-Identifier: Apache-2.0
import { send } from './api';
import { app } from './state.svelte';
import type { Prefs, PrefsPatch } from './types';

/**
 * Saves `patch`, only the keys that changed, so a save from a page loaded earlier undoes
 * nothing changed since elsewhere (docs/specs/user-prefs.md, rule 1). Throws the API's error.
 */
export async function savePrefs(patch: PrefsPatch): Promise<void> {
  const prefs = await send<Prefs>('PATCH', '/me/preferences', patch);
  if (app.me) app.me.prefs = prefs;
}
