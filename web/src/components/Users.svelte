<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Who may sign in (docs/specs/users-in-zbui.md). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { dateTime } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { SiteUser, UserRole, Users, UsersImport } from '../lib/types';
  import Confirm from './Confirm.svelte';

  const ROLE_NAMES = { viewer: 'Viewer', operator: 'Operator', admin: 'Admin' } as const;
  const CONTROL = 'control devices when device control is on';
  const UNWRITTEN = 'its last change could not be written; the next change tries again';

  const shown = $derived(app.site != null && app.site.users_source != null);
  const managed = $derived(app.site?.users_source === 'database');

  let users = $state<Users | null>(null);
  let preview = $state<UsersImport | null>(null);
  let newEmail = $state('');
  let newRole = $state<UserRole>('viewer');
  let adding = $state<{ email: string; role: UserRole } | null>(null);
  let raising = $state<{ user: SiteUser; select: HTMLSelectElement } | null>(null);
  let removing = $state<SiteUser | null>(null);
  let proxyError = $state<string | null>(null);
  let status = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let switchConfirm = $state<Confirm>();
  let addConfirm = $state<Confirm>();
  let raiseConfirm = $state<Confirm>();
  let removeConfirm = $state<Confirm>();
  let heading = $state<HTMLHeadingElement>();
  let emailInput = $state<HTMLInputElement>();

  const when = (at: string | null) => (at ? dateTime(at, app.site?.timezone, app.clock) : '');
  const at = (email: string) => `/users?email=${encodeURIComponent(email)}`;
  const unwritten = $derived(
    users && !users.list_written ? `Sign-in proxy not updated: ${proxyError ?? UNWRITTEN}.` : null,
  );

  async function load(): Promise<void> {
    users = await get<Users>('/users');
    if (users.list_written) proxyError = null;
  }

  $effect(() => {
    void app.site; // reloaded on every `site` event, so another admin's change shows here
    if (!managed) return;
    load().catch((e) => (error = refusal(e)));
  });

  /** Sends a change; true when it was saved. A 503 was saved, but the sign-in proxy's list was
   * not written: that is announced in place of a refusal. */
  async function act(call: () => Promise<unknown>, done: string): Promise<boolean> {
    busy = true;
    error = null;
    status = '';
    try {
      await call();
      status = done;
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 503) {
        proxyError = e.detail;
        error = `Sign-in proxy not updated: ${e.detail}.`;
        return true;
      }
      error = `Not saved: ${refusal(e)}`;
      return false;
    } finally {
      await load().catch(() => {});
      busy = false;
    }
  }

  async function openSwitch(): Promise<void> {
    error = null;
    try {
      preview = await get<UsersImport>('/users/import');
      await tick();
      switchConfirm?.open();
    } catch (e) {
      error = refusal(e);
    }
  }

  async function doSwitch(): Promise<void> {
    busy = true;
    error = null;
    status = '';
    try {
      await send('POST', '/users/import');
      await app.reloadSite();
      status = `Viewers and operators are managed in ${app.appName} now.`;
    } catch (e) {
      if (e instanceof ApiError && e.status === 503) {
        // Switched, but the sign-in proxy's list was not written.
        proxyError = e.detail;
        error = `Sign-in proxy not updated: ${e.detail}.`;
        await app.reloadSite();
      } else {
        error = refusal(e);
      }
    } finally {
      busy = false;
    }
    heading?.focus();
  }

  async function openAdd(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    adding = { email: newEmail.trim(), role: newRole };
    await tick();
    addConfirm?.open();
  }

  async function doAdd(): Promise<void> {
    const a = adding!;
    const ok = await act(() => send('POST', '/users', a), `Added ${a.email}.`);
    if (ok) {
      newEmail = '';
      newRole = 'viewer';
    }
    emailInput?.focus();
  }

  function roleChanged(u: SiteUser, select: HTMLSelectElement): void {
    const role = select.value as UserRole;
    if (role === 'operator') {
      raising = { user: u, select };
      raiseConfirm?.open();
      return;
    }
    void setRole(u, role, select);
  }

  async function setRole(u: SiteUser, role: UserRole, select: HTMLSelectElement): Promise<void> {
    raising = null;
    const ok = await act(
      () => send('PATCH', at(u.email), { role }),
      `${u.email} is ${role === 'operator' ? 'an operator' : 'a viewer'}.`,
    );
    if (!ok) select.value = u.role;
    select.focus();
  }

  function raiseCancelled(): void {
    if (raising) raising.select.value = raising.user.role;
    raising = null;
  }

  async function openRemove(u: SiteUser): Promise<void> {
    removing = u;
    await tick();
    removeConfirm?.open();
  }

  async function doRemove(): Promise<void> {
    const u = removing!;
    removing = null;
    await act(() => send('DELETE', at(u.email)), `Removed ${u.email}.`);
    heading?.focus();
  }
</script>

{#if shown}
  <section class="card" aria-labelledby="users-heading">
    <h2 id="users-heading" tabindex="-1" bind:this={heading}>Users</h2>
    {#if managed && users}
      <ul class="users">
        {#each users.users as u (u.email)}
          <li>
            <div class="who">
              <span class="email">{u.email}</span>
              {#if u.role === 'admin'}
                <span class="muted">{ROLE_NAMES.admin}</span>
              {/if}
            </div>
            {#if u.role !== 'admin'}
              <p class="small muted">
                {#if u.added_by}Added by {u.added_by}, {when(u.added_at)}.{/if}
                {#if u.changed_by}Changed by {u.changed_by}, {when(u.changed_at)}.{/if}
              </p>
              <div class="row">
                <label class="sr-only" for="user-role-{u.email}">Role for {u.email}</label>
                <select
                  id="user-role-{u.email}"
                  value={u.role}
                  disabled={busy}
                  onchange={(e) => roleChanged(u, e.currentTarget)}
                >
                  <option value="viewer">{ROLE_NAMES.viewer}</option>
                  <option value="operator">{ROLE_NAMES.operator}</option>
                </select>
                <button disabled={busy} aria-label="Remove {u.email}" onclick={() => openRemove(u)}>
                  Remove
                </button>
              </div>
            {/if}
          </li>
        {/each}
      </ul>
      <p class="small muted">Admins are added on the host.</p>

      <form class="add" onsubmit={openAdd}>
        <label>
          Email
          <input
            type="email"
            required
            maxlength="254"
            autocomplete="off"
            bind:value={newEmail}
            bind:this={emailInput}
            aria-describedby={error ? 'users-error' : undefined}
          />
        </label>
        <label>
          Role
          <select bind:value={newRole}>
            <option value="viewer">{ROLE_NAMES.viewer}</option>
            <option value="operator">{ROLE_NAMES.operator}</option>
          </select>
        </label>
        <button type="submit" disabled={busy}>Add user</button>
      </form>
      {#if unwritten && !error}<div class="banner warn">{unwritten}</div>{/if}
    {:else if !managed}
      <p class="small muted">
        Everyone who can sign in is listed in config/sensable.yaml. Manage viewers and operators in {app.appName}
        instead to add and remove them here.
      </p>
      <p>
        <button disabled={busy} onclick={openSwitch}>Manage users in {app.appName}</button>
      </p>
    {/if}

    {#if error}<div id="users-error" class="banner crit" role="alert">{error}</div>{/if}
    <p class="small" role="status">{status}</p>

    <Confirm
      bind:this={switchConfirm}
      id="users-switch"
      title="Manage users in {app.appName}"
      action="Switch"
      onconfirm={doSwitch}
    >
      {#if preview}
        <p>This copies these users into {app.appName}'s database:</p>
        {#if preview.users.length}
          <ul>
            {#each preview.users as u (u.email)}<li>{u.email}: {u.role}</li>{/each}
          </ul>
        {:else}
          <p>No one but the admins.</p>
        {/if}
        <p>
          The {preview.admins}
          {preview.admins === 1 ? 'admin stays' : 'admins stay'} in config/sensable.yaml. From then on
          admins add and remove viewers and operators here, and editing their entries in config/sensable.yaml
          no longer changes who can sign in.
        </p>
        <p><strong>This is one-way: there is no switch back to the file.</strong></p>
      {/if}
    </Confirm>

    <Confirm
      bind:this={addConfirm}
      id="user-add"
      title="Add {adding?.email ?? ''}?"
      action="Add user"
      onconfirm={doAdd}
      oncancel={() => emailInput?.focus()}
    >
      {#if adding}
        <p>
          {adding.email} will be able to sign in and see every device and alert{adding.role ===
          'operator'
            ? `, and ${CONTROL}`
            : ''}.
        </p>
      {/if}
    </Confirm>

    <Confirm
      bind:this={raiseConfirm}
      id="user-raise"
      title="Make {raising?.user.email ?? ''} an operator?"
      action="Make operator"
      onconfirm={() => raising && setRole(raising.user, 'operator', raising.select)}
      oncancel={raiseCancelled}
    >
      {#if raising}<p>{raising.user.email} will be able to {CONTROL}.</p>{/if}
    </Confirm>

    <Confirm
      bind:this={removeConfirm}
      id="user-remove"
      title="Remove {removing?.email ?? ''}?"
      action="Remove"
      onconfirm={doRemove}
      oncancel={() => (removing = null)}
    >
      {#if removing}
        <p>
          {removing.email} will no longer be able to sign in. Their preferences are kept if they are added
          again.
        </p>
      {/if}
    </Confirm>
  </section>
{/if}

<style>
  .users {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 12px;
  }
  .who {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    overflow-wrap: anywhere;
  }
  .users p {
    margin: 2px 0 4px;
  }
  .add {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: end;
    margin-top: 12px;
  }
  .add label {
    display: grid;
    gap: 2px;
  }
</style>
