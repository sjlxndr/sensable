// SPDX-License-Identifier: Apache-2.0
// Mirrors the API schemas in docs/api/openapi.json.
import type { FirmwareStatus } from './firmware';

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
  /** Optional parts of a panel not copied, such as an entry whose device is unknown. */
  unresolved_optional: string[];
  /** Config paths Sensable would refuse, each with the reason; the switch is refused while any. */
  invalid: string[];
}

export interface HiddenDevice {
  id: string;
  label: string;
}

export interface Site {
  /** The app's own name, shown where the UI names the software (docs/specs/app-name.md). */
  app_name: string;
  name: string;
  timezone: string;
  /** Whether the site has a latitude and longitude, which sunrise and sunset events need. */
  has_location: boolean;
  units: { temperature: 'celsius' | 'fahrenheit' };
  features: { control: boolean; pairing: boolean; firmware: boolean; push: boolean };
  locations: Location[];
  /** `config` while config/sensable.yaml sets locations; `database` once an admin moved them. */
  locations_source: 'config' | 'database';
  /** `database` once an admin moved panels and device settings out of config/sensable.yaml. */
  device_settings_source: 'config' | 'database';
  /** `database` once an admin moved control, pairing, metrics and firmware updates into Sensable. */
  features_source: 'config' | 'database';
  /** `config` while config/sensable.yaml sets alert rules and settings; `database` after the switch. */
  alerts_source: 'config' | 'database';
  /** `database` once viewers and operators are managed in Sensable; null under the LAN-only verifier. */
  users_source: 'config' | 'database' | null;
  /** `alerts.defaults.stale_after` (`2h`); null when the site has no default. */
  stale_after_default: string | null;
  /** One entry per enabled transport. */
  transports: Transport[];
  version: string;
  branding: Branding;
  /** The Apple touch icon's URL in force (docs/specs/app-icons.md). */
  apple_touch_icon: string;
}

/** What a transport can do (docs/specs/transports.md, "Capability flags"). */
export type Capability =
  | 'complete_list'
  | 'pairing'
  | 'rename'
  | 'remove'
  | 'maintenance'
  | 'raw_messages'
  | 'commands'
  | 'settings'
  | 'firmware';

/** A labeled fact a transport reports for the Settings page. */
export interface TransportFact {
  label: string;
  value: unknown;
}

/** An enabled transport and its health (`TransportOut`, docs/specs/transports.md). */
export interface Transport {
  /** Its folder's name, and what `Device.transport` holds for the devices it owns. */
  kind: string;
  title: string;
  experimental: boolean;
  capabilities: string[];
  /** Whether its MQTT connection is up. */
  connected: boolean;
  /** What it says of the network behind it; null when it says nothing. */
  upstream: 'online' | 'offline' | null;
  facts: TransportFact[];
  /** Read only by the transport's own web code. */
  details: Record<string, unknown>;
}

/** How the installed app presents itself (docs/specs/site-settings.md). */
export interface Branding {
  description: string;
  /** `#rrggbb`. */
  theme_color: string;
}

/** `GET /site/settings`: the site's default preferences, its branding, and its name and time
 * zone with where they come from. */
export interface SiteSettings {
  user_defaults: {
    push: Pick<PushPrefs, 'enabled' | 'min_severity' | 'resolved' | 'sticky_critical'>;
    display: DisplayPrefs;
  };
  branding: Branding;
  site: { name: string; timezone: string; latitude: number | null; longitude: number | null };
  site_source: 'config' | 'database';
  units: { temperature: 'celsius' | 'fahrenheit' };
  retention: { raw_messages: string; readings: string };
  units_retention_source: 'config' | 'database';
  icons: SiteIcons;
}

/** The app icons in force (docs/specs/app-icons.md); also what `PUT` and `DELETE
 * /site/icons` answer. */
export interface SiteIcons {
  source: 'built-in' | 'uploaded';
  urls: { icon_192: string; icon_512: string; maskable_512: string; apple_180: string };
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
  /** Computed by Sensable from other properties (docs/specs/derived-humidity.md). */
  derived: boolean;
  /** The layer the spec comes from below any override (docs/specs/transports.md). */
  source: 'self-description' | 'inference' | 'derived';
  /** An admin's override: the fields it names, each replacing that field of `source`. */
  override?: Partial<Record<PropertyField, unknown>> | null;
  /** Each field `override` names, with its value from `source`; null without an override. */
  below?: Partial<Record<PropertyField, unknown>> | null;
}

/** A field an admin's property override may set. */
export type PropertyField =
  | 'label'
  | 'unit'
  | 'type'
  | 'category'
  | 'value_min'
  | 'value_max'
  | 'value_step'
  | 'value_on'
  | 'value_off'
  | 'values'
  | 'settable';

export interface DeviceName {
  name: string;
  name_refs: string[];
  id_label: string | null;
}

export interface Device {
  id: string;
  /** The kind of the transport that owns it; `Site.transports` has no entry for it while that
   * transport is not enabled. */
  transport: string;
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
  designation: Designation | null;
  /** The readings chosen for the card, in order; null for the automatic choice. */
  card_properties: string[] | null;
  /** The label set in Sensable; null for none. `label` is the name shown. */
  stored_label: string | null;
  /** What the device says about its firmware; null when it says nothing or its transport has no
   * firmware updates (docs/specs/firmware-updates.md). */
  firmware: FirmwareStatus | null;
}

/**
 * A device's designation, as its type's folder defines it (docs/specs/kind-add-ons.md). Every
 * type has `kind` and `name`; null on a device whose type is not installed.
 */
export interface Designation {
  kind: string;
  name: string;
  /** The device kind's id, on a designation of a kinded type (docs/specs/designation-kinds.md). */
  device_kind?: string;
}

/** A device kind an admin made (docs/specs/designation-kinds.md). */
export interface DeviceKind {
  id: string;
  name: string;
  /** How many devices in their transports' device lists carry a designation of the kind. */
  used_by: number;
}

/**
 * A panel on a location, or on the home page (docs/specs/location-panels.md,
 * docs/specs/home-panels.md, docs/specs/kind-add-ons.md).
 */
export interface Panel {
  /** The panel's kind, the name of its folder under web/src/panels/kinds/. */
  kind: string;
  id: string;
  /** Null for a panel at the top of the home page. */
  location_id: string | null;
  title: string;
  /** Whether the panel has something to draw; false while its kind is not installed. */
  available: boolean;
  /** Whether the panel has a place on a page: `location_id` is null or names a real location. */
  placed: boolean;
  /** Whether the panel's kind is installed. */
  installed: boolean;
  /**
   * The kind's settings, which only the kind reads. Null for an unavailable panel unless the
   * reader is an admin, and for a panel whose kind is not installed.
   */
  settings: unknown;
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

export type Severity = 'info' | 'warning' | 'critical';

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
  /** Null unless the alert fires and is acknowledged (docs/specs/alerts-ack.md). */
  acknowledged: AlertAck | null;
}

export interface AlertAck {
  at: string;
  /** Null: until the alert clears. */
  until: string | null;
  /** Null unless the site has more than one user. */
  by: string | null;
}

export interface AlertEvent {
  id: number;
  ts: string;
  rule_id: string;
  device_id: string;
  kind: 'fired' | 'escalated' | 'eased' | 'resolved' | 'reminder';
  /** The alert's level; for `resolved`, the highest it reached. */
  severity: Severity;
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
  sticky_critical: boolean;
}

export type Theme = 'system' | 'light' | 'dark';
export type Clock = '12h' | '24h';

export interface DisplayPrefs {
  theme: Theme;
  /** null: the browser's locale decides. */
  clock: Clock | null;
  /** One of `RANGES`' hours. */
  range_hours: number;
}

export interface Prefs {
  units: 'celsius' | 'fahrenheit' | null;
  push: PushPrefs;
  display: DisplayPrefs;
}

/** A change to some preferences, as `PATCH /me/preferences` takes it. */
export interface PrefsPatch {
  units?: Prefs['units'];
  push?: Partial<PushPrefs>;
  display?: Partial<DisplayPrefs>;
}

export interface AlertRule {
  id: string;
  name: string;
  kind: string;
  severity: string;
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

/** Device control, pairing, metrics and firmware updates (docs/specs/features-switch.md). */
export interface FeatureValues {
  control: boolean;
  pairing: boolean;
  metrics: boolean;
  firmware: boolean;
}

export type FeatureKey = keyof FeatureValues;

export interface FeatureChange {
  by: string;
  at: string;
  value: boolean;
}

export interface Features extends FeatureValues {
  source: 'config' | 'database';
  /** Per key, the latest change in Sensable; null before the switch. */
  changed: Record<FeatureKey, FeatureChange | null>;
}

/** Alert rules and settings managed in Sensable (docs/specs/alerts-switch.md). */
export interface AlertLevel {
  on: boolean;
  value: number | null;
}

export interface AlertRuleSpec {
  name: string;
  /** A device id; null matches every device. */
  device: string | null;
  /** A location id; null matches every location. */
  location: string | null;
  property: string;
  direction: 'above' | 'below';
  levels: Record<Severity, AlertLevel>;
  hysteresis: number;
  /** How long a breach lasts before it fires (`10m`); `0s` fires at once. */
  hold: string;
  /** Null: the default repeat. */
  repeat: string | null;
}

export interface AlertRuleConfig extends AlertRuleSpec {
  id: string;
  /** False when the rule names a device Sensable does not know; it matches nothing. */
  device_found: boolean;
}

export interface AlertSettings {
  offline: { on: boolean; severity: Severity };
  stale: { on: boolean; severity: Severity; after: string | null };
  battery_low: {
    on: boolean;
    severity: Severity;
    percent: number;
    hysteresis: number;
    repeat: string | null;
  };
  firmware_update: { on: boolean; severity: Severity };
  /** Null: no reminders. */
  repeat: string | null;
  max_notifications_per_hour: number;
}

/** `automation-not-followed`'s settings, held apart from the others (docs/specs/automation-not-followed.md). */
export interface NotFollowed {
  on: boolean;
  severity: Severity;
  after: string;
}

export interface AlertsConfig {
  source: 'config' | 'database';
  settings: AlertSettings;
  not_followed: NotFollowed;
  rules: AlertRuleConfig[];
}

/** A device's own setting of a rule or built-in alert; null uses the site's
 * (docs/specs/alerts-per-device.md). */
export interface AlertOverride {
  on: boolean;
  severity: Severity | null;
  percent: number | null;
  levels: Record<Severity, AlertLevel> | null;
}

export interface DeviceAlertRule {
  id: string;
  name: string;
  kind: 'threshold' | 'offline' | 'stale' | 'battery' | 'firmware' | 'automation';
  property: string | null;
  direction: 'above' | 'below' | null;
  /** Whether the rule matches the device. */
  applies: boolean;
  /** What the device uses with no override. */
  site: {
    on: boolean;
    severity: Severity | null;
    percent: number | null;
    after: string | null;
    levels: Record<Severity, AlertLevel> | null;
  };
  override: AlertOverride | null;
}

/** GET /devices/{id}/alerts. */
export interface DeviceAlerts {
  off: boolean;
  rules: DeviceAlertRule[];
}

/** What switching alerts to the database copies (GET /alerts/import). */
export interface AlertsImport {
  settings: AlertSettings;
  rules: (AlertRuleSpec & { id: string })[];
  unresolved: string[];
  adjusted: { rule: string | null; field: string; value: unknown }[];
  dropped: { rule: string; reason: string }[];
}

/** docs/specs/users-in-zbui.md */
export type UserRole = 'viewer' | 'operator';

export interface SiteUser {
  email: string;
  role: UserRole | 'admin';
  added_by: string | null;
  added_at: string | null;
  changed_by: string | null;
  changed_at: string | null;
}

export interface Users {
  source: 'config' | 'database' | null;
  /** False while the list for the sign-in proxy could not be written. */
  list_written: boolean;
  users: SiteUser[];
}

export interface UsersImport {
  users: { email: string; role: UserRole }[];
  admins: number;
}
