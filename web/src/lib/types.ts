// SPDX-License-Identifier: Apache-2.0
// Mirrors the API schemas in docs/api/openapi.json.

export interface Location {
  id: string;
  name: string;
  parent: string | null;
}

/** What switching locations to the database copies (GET /locations/import). */
export interface LocationImport {
  locations: number;
  devices: number;
  unresolved: string[];
}

/** What switching device settings to the database copies (GET /device-settings/import). */
export interface DeviceSettingsImport {
  devices: number;
  panels: number;
  unresolved: string[];
  /** Optional parts not copied, such as a compare series whose device is unknown or hidden. */
  unresolved_optional: string[];
  /** Config paths zbui would refuse, each with the reason; the switch is refused while any. */
  invalid: string[];
}

export interface HiddenDevice {
  id: string;
  label: string;
}

export interface Site {
  name: string;
  timezone: string;
  units: { temperature: 'celsius' | 'fahrenheit' };
  features: { control: boolean; pairing: boolean; push: boolean };
  locations: Location[];
  /** `config` while config/zbui.yaml sets locations; `database` once an admin moved them. */
  locations_source: 'config' | 'database';
  /** `database` once an admin moved panels, hidden and stale-after out of config/zbui.yaml. */
  device_settings_source: 'config' | 'database';
  /** `alerts.defaults.stale_after` (`2h`); null when the site has no default. */
  stale_after_default: string | null;
  bridge: {
    state: string | null;
    version: string | null;
    coordinator: string | null;
    channel: number | null;
    permit_join: boolean | null;
    /** RFC 3339; null while joining is closed. */
    permit_join_end: string | null;
    mqtt_connected: boolean;
  };
  version: string;
}

export interface Property {
  property: string;
  type: 'numeric' | 'binary' | 'enum' | 'text' | 'list' | 'composite' | 'unknown';
  name: string;
  label?: string | null;
  unit?: string | null;
  access: number;
  writable: boolean;
  diagnostic: boolean;
  value_min?: number | null;
  value_max?: number | null;
  value_step?: number | null;
  value_on?: unknown;
  value_off?: unknown;
  values?: unknown[] | null;
  description?: string | null;
  category?: string | null;
  group?: string | null;
  /** Computed by zbui from other properties (docs/specs/derived-humidity.md). */
  derived: boolean;
}

export interface DeviceName {
  name: string;
  name_refs: string[];
  id_label: string | null;
}

export interface Device {
  id: string;
  friendly_name: string;
  label: string;
  location: Location | null;
  type: string | null;
  model: string | null;
  vendor: string | null;
  description: string | null;
  power_source: string | null;
  battery_powered: boolean;
  in_catalog: boolean;
  availability: 'online' | 'offline' | null;
  last_seen: string | null;
  properties: Property[];
  state: Record<string, unknown>;
  /** The device's own stale-after (`30m`); null when it uses the site default. */
  stale_after: string | null;
}

/** A cycles panel's own settings; device references are IEEE addresses. */
export interface CyclesSettings {
  device: string;
  property: string;
  above: number;
  /** Null when there is no compare series or its device is unavailable. */
  compare: { device: string; property: string } | null;
}

/** A panel on a location (docs/specs/location-panels.md). */
export interface CyclesPanel {
  kind: 'cycles';
  id: string;
  location_id: string;
  title: string;
  /** Whether the panel's device is in the device list and not hidden. */
  available: boolean;
  /** Whether `location_id` names a location that exists. */
  placed: boolean;
  /** Null for an unavailable panel unless the reader is an admin. */
  settings: CyclesSettings | null;
}

// One member per panel kind (docs/specs/panels.md).
export type Panel = CyclesPanel;

/** GET /panels/{id}/summary for a cycles panel. */
export interface CyclesSummary {
  kind: 'cycles';
  /** Null when the device has no reading within its stale-after. */
  on: boolean | null;
  /** RFC 3339; null when the state has not changed in the last 7 days, or `on` is null. */
  since: string | null;
  today_starts: number;
  today_on_seconds: number;
}

export type PanelSummary = CyclesSummary;

export interface Interval {
  start: string;
  end: string;
  ongoing: boolean;
}

export interface Cycles {
  device_id: string;
  panel_id: string;
  property: string;
  above: number;
  from: string;
  to: string;
  starts: number;
  completed: number;
  avg_on_seconds: number | null;
  on_seconds: number;
  intervals?: Interval[];
}

export interface DailyCyclesItem {
  date: string;
  starts: number;
  completed: number;
  avg_on_seconds: number | null;
  on_seconds: number;
  compare_min: number | null;
  compare_avg: number | null;
  compare_max: number | null;
}

export interface DailyCycles {
  device_id: string;
  panel_id: string;
  property: string;
  timezone: string;
  compare: { device_id: string; property: string; unit: string | null } | null;
  items: DailyCyclesItem[];
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface Point {
  ts: string;
  value: number | null;
  min?: number | null;
  max?: number | null;
  count?: number | null;
}

export interface Series {
  device_id: string;
  property: string;
  unit: string | null;
  resolution: 'raw' | 'hour';
  from: string;
  to: string;
  items: Point[];
}

export interface Alert {
  rule_id: string;
  rule_name: string;
  rule_kind: string;
  severity: 'info' | 'warning' | 'critical';
  state: 'pending' | 'firing';
  since: string;
  device_id: string;
  device_label: string;
  location: string | null;
  property: string | null;
  value: number | null;
}

export interface AlertEvent {
  id: number;
  ts: string;
  rule_id: string;
  device_id: string;
  kind: 'fired' | 'resolved' | 'reminder';
  severity: string;
  title: string;
  body: string;
  value: number | null;
}

export interface PushPrefs {
  enabled: boolean;
  min_severity: 'info' | 'warning' | 'critical';
  resolved: boolean;
  muted_rules: string[];
  muted_locations: string[];
}

export interface Prefs {
  units: 'celsius' | 'fahrenheit' | null;
  push: PushPrefs;
}

export interface PushSubscription {
  id: string;
  endpoint_host: string;
  user_agent: string | null;
  created_at: string;
  last_success_at: string | null;
}

export interface Me {
  email: string;
  roles: string[];
  prefs: Prefs;
  vapid_public_key: string | null;
  push_subscriptions: PushSubscription[];
}
