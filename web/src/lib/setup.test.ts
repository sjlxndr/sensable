// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { setupReasons } from './setup';
import type { Device } from './types';

const device = (over: Partial<Device>): Device =>
  ({
    id: 'zigbee:0x00158d0000000001',
    friendly_name: 'greenhouse_th',
    label: 'Greenhouse sensor',
    location: { id: 'greenhouse', name: 'Greenhouse', parent: null },
    in_catalog: true,
    ...over,
  }) as Device;

describe('setupReasons', () => {
  test('a named and placed device is set up', () => {
    expect(setupReasons(device({}), true)).toEqual([]);
  });

  test('a device still named by its IEEE address is not', () => {
    const d = device({ friendly_name: '0x00158d0000000001' });
    expect(setupReasons(d, true)).toEqual(['Named by its address']);
    expect(setupReasons(d, false)).toEqual(['Named by its address']);
  });

  test('a device without a location is not, while locations are managed in Sensable', () => {
    const d = device({ location: null });
    expect(setupReasons(d, true)).toEqual(['No location']);
    expect(setupReasons(d, false)).toEqual([]);
  });

  test('gives both reasons when both hold', () => {
    const d = device({ friendly_name: '0x00158d0000000001', location: null });
    expect(setupReasons(d, true)).toEqual(['Named by its address', 'No location']);
  });

  test('a device Zigbee2MQTT does not list is never listed', () => {
    const d = device({ id: 'unknown-0123456789abcdef', in_catalog: false, location: null });
    expect(setupReasons(d, true)).toEqual([]);
    const ieee = device({ friendly_name: '0x00158d0000000001', in_catalog: false });
    expect(setupReasons(ieee, true)).toEqual([]);
  });
});
