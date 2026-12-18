// SPDX-License-Identifier: Apache-2.0
import { ApiError, get, onSessionExpired, SessionExpired } from './api';
import { mergeIntent, type Intent } from './commands';
import {
  mergeRequest as mergeFirmwareRequest,
  type FirmwareRequest,
  type FirmwareStatus,
} from './firmware';
import type { TempUnit } from './format';
import { DEFAULT_RANGE_HOURS } from './ranges';
import { applyDeviceRead, applyRead, Changes, deviceKey } from './reads';
import { mergeRemote, requestKey, type RemoteRequest } from './remote';
import { checkForUpdate } from './sw-update';
import type { TransportModule } from './transport';
import type {
  Alert,
  Capability,
  Clock,
  Device,
  Me,
  DeviceKind,
  Page,
  Panel,
  PrefsPatch,
  Site,
  Transport,
} from './types';

class AppState {
  site = $state<Site | null>(null);

  /** The app's own name: the site's answer, or Sensable before it has loaded
   * (docs/specs/app-name.md, Behavior 4). */
  get appName(): string {
    return this.site?.app_name ?? 'Sensable';
  }
  me = $state<Me | null>(null);
  devices = $state<Record<string, Device>>({});
  /** Whether the device list has loaded since the page opened: `devices` is empty until then. */
  devicesLoaded = $state(false);
  /** The device kinds admins made, by name; reloaded with the site. */
  kinds = $state<DeviceKind[]>([]);
  /** Every panel on the site, in order; replaced on each reload, so watchers see a `site` event. */
  panels = $state<Panel[]>([]);
  alerts = $state<Alert[]>([]);
  /** Tracked device commands by id, pending and recently ended (docs/specs/command-tracking.md). */
  commands = $state<Record<string, Intent>>({});
  /** The latest request per device setting seen in events, by `requestKey`
   * (docs/specs/remote-settings.md). */
  remoteRequests = $state<Record<string, RemoteRequest>>({});
  /** Firmware checks and updates by id; admins only (docs/specs/firmware-updates.md, Behavior 12). */
  firmwareRequests = $state<Record<string, FirmwareRequest>>({});
  private commandChanges = new Changes();
  private deviceChanges = new Changes();
  private firmwareChanges = new Changes();
  private transportChanges = new Changes();
  /** Bumped per device on each `automation` event; its Automation rules section reads them again
   * (docs/specs/automations.md). */
  automationChanges = $state<Record<string, number>>({});
  /** `expired`: the session ended, and the stream stays closed until the user signs in again. */
  live = $state<'connecting' | 'live' | 'offline' | 'expired'>('connecting');
  sessionExpired = $state(false);
  error = $state<string | null>(null);
  now = $state(Date.now());
  /** Bumped on each live state message; charts watch it to append points. */
  tick = $state(0);
  /** Bumped when the stream reconnects; charts and panels reload what they missed meanwhile. */
  resyncs = $state(0);
  /** Bumped when the system color scheme changes; charts redraw with the scheme's colors. */
  scheme = $state(0);
  lastEvent = $state<{ device: string; ts: string; state: Record<string, unknown> } | null>(null);
  /** The installed transports' web code by kind, as `start` was handed it; tests set it directly. */
  transportModules: Record<string, TransportModule> = {};
  /** A result to announce on the page navigated to (`path`) after the page that produced it. */
  notice = $state<{ path: string; text: string } | null>(null);

  get tempUnit(): TempUnit {
    return this.me?.prefs.units ?? this.site?.units.temperature ?? 'celsius';
  }

  /** The time range charts start at: the user's last pick (docs/specs/user-prefs.md, rule 6). */
  get rangeHours(): number {
    return this.me?.prefs.display.range_hours ?? DEFAULT_RANGE_HOURS;
  }

  get clock(): Clock | null {
    return this.me?.prefs.display.clock ?? null;
  }

  get deviceList(): Device[] {
    return Object.values(this.devices);
  }

  has(role: 'viewer' | 'operator' | 'admin'): boolean {
    const rank = { viewer: 0, operator: 1, admin: 2 } as const;
    return (this.me?.roles ?? []).some((r) => rank[r as keyof typeof rank] >= rank[role]);
  }

  /** The enabled transport of this kind; none while it is not enabled. */
  transport(kind: string): Transport | undefined {
    return this.site?.transports.find((t) => t.kind === kind);
  }

  /** The device's owning transport; none while it is not enabled. */
  transportOf(device: Device): Transport | undefined {
    return this.transport(device.transport);
  }

  /** Whether the device's owning transport is enabled and has the capability. */
  can(device: Device, capability: Capability): boolean {
    return !!this.transportOf(device)?.capabilities.includes(capability);
  }

  /** The web code of the device's owning transport, while it is enabled and installed. */
  transportModuleOf(device: Device): TransportModule | undefined {
    return this.transportOf(device) && this.transportModules[device.transport];
  }

  /** Each enabled transport whose web code is installed, in the site's order. */
  get enabledTransports(): { entry: Transport; module: TransportModule }[] {
    return (this.site?.transports ?? []).flatMap((entry) => {
      const module = this.transportModules[entry.kind];
      return module ? [{ entry, module }] : [];
    });
  }

  private es: EventSource | null = null;
  /** Set while reconnect() is checking the session; a second trigger leaves it to that check. */
  private reconnecting = false;
  private retry: ReturnType<typeof setTimeout> | undefined;
  /** Whether a stream has opened since the page loaded, across reconnect()'s new streams. */
  private opened = false;
  /** Bumped by each preference edit; a /me reload begun before one is not applied. */
  private prefsEdits = 0;
  /** Preference saves not yet answered; a /me reload sent or answered while one is in flight
   * is not applied. */
  private prefsSaving = 0;

  /** Shows a preference change at once, ahead of its save (`savePrefs`), which ends with
   * `prefsSaved`. */
  editPrefs(patch: PrefsPatch): void {
    this.prefsEdits++;
    this.prefsSaving++;
    if (!this.me) return;
    const p = this.me.prefs;
    this.me.prefs = {
      ...p,
      ...patch,
      push: { ...p.push, ...patch.push },
      display: { ...p.display, ...patch.display },
    };
  }

  /** A save `editPrefs` began has been answered, or has failed. */
  prefsSaved(): void {
    this.prefsSaving--;
  }

  async load(): Promise<void> {
    const changed = this.transportChanges.begin();
    try {
      const kinds = this.loadKinds();
      const [site, me, alerts, panels] = await Promise.all([
        get<Site>('/site'),
        get<Me>('/me'),
        get<Alert[]>('/alerts'),
        get<Panel[]>('/panels'),
      ]);
      // Before the site: pages render once it is set, and a location page needs its panels.
      this.panels = panels;
      await kinds;
      this.site = this.withChanges(site, changed);
      this.me = me;
      this.alerts = alerts;
      await this.loadDevices();
      await this.loadCommands();
      await this.loadTransports();
      await this.loadFirmware();
      this.error = null;
    } catch (e) {
      if (e instanceof SessionExpired) return;
      this.error = e instanceof ApiError ? e.detail : String(e);
    } finally {
      this.transportChanges.end(changed);
    }
  }

  /** A `/site` answer, keeping the transport entries changed while it was read. */
  private withChanges(site: Site, changed: ReadonlySet<string>): Site {
    const held = Object.fromEntries((this.site?.transports ?? []).map((t) => [t.kind, t]));
    const transports = applyRead(
      held,
      site.transports,
      (t) => t.kind,
      changed,
      (_, t) => t,
    );
    return { ...site, transports: Object.values(transports) };
  }

  async loadDevices(): Promise<void> {
    await this.deviceChanges.read(
      async () => {
        const all: Device[] = [];
        let cursor: string | null = null;
        do {
          const q: string = cursor
            ? `?limit=500&cursor=${encodeURIComponent(cursor)}`
            : '?limit=500';
          const page: Page<Device> = await get<Page<Device>>(`/devices${q}`);
          all.push(...page.items);
          cursor = page.next_cursor;
        } while (cursor);
        return all;
      },
      (all, changed) => {
        this.devices = applyDeviceRead(this.devices, all, changed);
        this.devicesLoaded = true;
      },
    );
  }

  /**
   * The site changed: the site, each device's location, panels, rescoped alerts, and /me, whose
   * preferences take the site's defaults (docs/specs/site-settings.md).
   */
  async reloadSite(): Promise<void> {
    try {
      await this.readSite();
      await this.loadKinds();
      await this.loadDevices();
      this.panels = await get<Panel[]>('/panels');
      await this.refreshAlerts();
      const edits = this.prefsEdits;
      const quiet = this.prefsSaving === 0;
      const me = await get<Me>('/me');
      if (quiet && edits === this.prefsEdits && this.prefsSaving === 0) this.me = me;
    } catch {
      /* next event or reconnect will retry */
    }
  }

  /** The site alone: a transport's change between the first load and the stream opening was
   * sent to no stream. Panels are left as they are, so charts do not fetch again. */
  private async loadSite(): Promise<void> {
    try {
      await this.readSite();
    } catch {
      /* next event or reconnect will retry */
    }
  }

  private readSite(): Promise<void> {
    return this.transportChanges.read(
      () => get<Site>('/site'),
      (site, changed) => (this.site = this.withChanges(site, changed)),
    );
  }

  /** The device kinds. An older color after a cutover back has none to read, so a failure
   * keeps the list it had (ADR-0032). */
  private async loadKinds(): Promise<void> {
    try {
      this.kinds = await get<DeviceKind[]>('/device-kinds');
    } catch {
      /* next event or reconnect will retry */
    }
  }

  async loadPanels(): Promise<void> {
    try {
      this.panels = await get<Panel[]>('/panels');
    } catch {
      /* next event or reconnect will retry */
    }
  }

  async loadCommands(): Promise<void> {
    try {
      await this.commandChanges.read(
        () => get<Intent[]>('/commands'),
        (list, changed) =>
          (this.commands = applyRead(this.commands, list, (it) => it.id, changed, mergeIntent)),
      );
    } catch {
      /* the next reconnect or deadline read will retry */
    }
  }

  /** The firmware checks and updates Sensable tracks, for an admin; nobody else reads them. */
  async loadFirmware(): Promise<void> {
    if (!this.has('admin')) return;
    try {
      await this.firmwareChanges.read(
        () => get<FirmwareRequest[]>('/firmware/requests'),
        (list, changed) =>
          (this.firmwareRequests = applyRead(
            this.firmwareRequests,
            list,
            (r) => r.id,
            changed,
            mergeFirmwareRequest,
          )),
      );
    } catch {
      /* the next reconnect will retry */
    }
  }

  /** An intent from a `command` event or a command's answer. */
  holdCommand(it: Intent): void {
    this.commands[it.id] = mergeIntent(this.commands[it.id], it);
    this.commandChanges.note(it.id);
  }

  /** A request from a `firmware-request` event or a check's or update's answer. */
  holdFirmwareRequest(r: FirmwareRequest): void {
    this.firmwareRequests[r.id] = mergeFirmwareRequest(this.firmwareRequests[r.id], r);
    this.firmwareChanges.note(r.id);
  }

  /** What each enabled transport keeps for itself. */
  private async loadTransports(): Promise<void> {
    await Promise.all(this.enabledTransports.map(({ module }) => module.load?.()));
  }

  async refreshAlerts(): Promise<void> {
    try {
      this.alerts = await get<Alert[]>('/alerts');
    } catch {
      /* next event or reconnect will retry */
    }
  }

  start(transports: Record<string, TransportModule>): void {
    this.transportModules = transports;
    onSessionExpired(() => {
      this.sessionExpired = true;
      this.live = 'expired';
      this.es?.close();
    });
    setInterval(() => (this.now = Date.now()), 30_000);
    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => this.scheme++);
    void this.load().then(() => this.connect());
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && this.live !== 'live') void this.reconnect();
    });
  }

  private connect(): void {
    if (this.sessionExpired) return;
    this.es?.close();
    const es = new EventSource('/api/v1/events');
    this.es = es;
    es.onopen = () => {
      // A cutover ends the stream, so an open is when a new build may be waiting.
      void checkForUpdate('serviceWorker' in navigator ? navigator.serviceWorker : undefined);
      // Resync on every (re)connect: anything published before the stream opened was missed.
      if (this.opened) {
        void this.load();
        this.resyncs++;
      } else {
        void this.loadSite();
        void this.loadDevices().then(() => this.refreshAlerts());
        void this.loadCommands();
        void this.loadTransports();
        void this.loadFirmware();
      }
      this.opened = true;
      this.live = 'live';
    };
    es.onerror = () => {
      this.live = navigator.onLine ? 'connecting' : 'offline';
      // EventSource retries by itself; check whether the reason is an expired session.
      if (es.readyState === EventSource.CLOSED) void this.reconnect();
    };
    es.addEventListener('state', (ev) => {
      const m = JSON.parse((ev as MessageEvent).data);
      const d = this.devices[m.device];
      if (!d) return void this.loadDevices();
      d.state = { ...d.state, ...m.state };
      d.last_seen = m.ts;
      for (const k of Object.keys(m.state)) this.deviceChanges.note(deviceKey(d.id, 'state', k));
      this.deviceChanges.note(deviceKey(d.id, 'last_seen'));
      this.lastEvent = m;
      this.tick++;
    });
    es.addEventListener('availability', (ev) => {
      const m = JSON.parse((ev as MessageEvent).data);
      const d = this.devices[m.device];
      if (!d) return;
      d.availability = m.state;
      this.deviceChanges.note(deviceKey(d.id, 'availability'));
    });
    es.addEventListener('command', (ev) => {
      this.holdCommand(JSON.parse((ev as MessageEvent).data) as Intent);
    });
    es.addEventListener('remote-setting', (ev) => {
      const r = JSON.parse((ev as MessageEvent).data) as RemoteRequest;
      const k = requestKey(r.device, r.key);
      this.remoteRequests[k] = mergeRemote(this.remoteRequests[k], r);
    });
    es.addEventListener('firmware', (ev) => {
      const m = JSON.parse((ev as MessageEvent).data) as {
        device: string;
        firmware: FirmwareStatus | null;
      };
      const d = this.devices[m.device];
      if (!d) return;
      d.firmware = m.firmware;
      this.deviceChanges.note(deviceKey(d.id, 'firmware'));
    });
    es.addEventListener('firmware-request', (ev) => {
      const r = JSON.parse((ev as MessageEvent).data) as FirmwareRequest;
      this.holdFirmwareRequest(r);
      // The event leaves out an error's text: read the list for it.
      if (r.status === 'error') void this.loadFirmware();
    });
    es.addEventListener('automation', (ev) => {
      const m = JSON.parse((ev as MessageEvent).data) as { device: string };
      this.automationChanges[m.device] = (this.automationChanges[m.device] ?? 0) + 1;
    });
    es.addEventListener('alert', () => void this.refreshAlerts());
    es.addEventListener('alert-ack', () => void this.refreshAlerts());
    // A device leaving or joining the device list changes which panels are available.
    es.addEventListener('catalog', () => void this.loadDevices().then(() => this.loadPanels()));
    es.addEventListener('site', () => void this.reloadSite());
    // One whole entry, replacing the entry of its kind.
    es.addEventListener('transport', (ev) => {
      const t = JSON.parse((ev as MessageEvent).data) as Transport;
      if (!this.site) return;
      const i = this.site.transports.findIndex((x) => x.kind === t.kind);
      if (i >= 0) this.site.transports[i] = t;
      else this.site.transports.push(t);
      this.transportChanges.note(t.kind);
    });
    // Every installed transport's events, each handled only while its transport is enabled: the
    // site the stream opens with may not have loaded yet.
    for (const module of Object.values(this.transportModules)) {
      for (const [name, handle] of Object.entries(module.events ?? {})) {
        es.addEventListener(name, (ev) => {
          if (this.transport(module.kind)) handle(JSON.parse((ev as MessageEvent).data));
        });
      }
    }
  }

  private async reconnect(): Promise<void> {
    // An expired session needs a sign-in, which reloads the page; retrying cannot reconnect.
    if (this.reconnecting || this.sessionExpired) return;
    this.reconnecting = true;
    clearTimeout(this.retry); // a trigger during the wait retries now instead
    this.es?.close();
    try {
      await get<Me>('/me'); // triggers sessionExpired if that's the cause
      this.connect();
    } catch {
      this.retry = setTimeout(() => void this.reconnect(), 10_000);
    } finally {
      this.reconnecting = false;
    }
  }
}

export const app = new AppState();
