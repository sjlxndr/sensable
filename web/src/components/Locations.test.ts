// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The managed list: each location's name, its id in brackets, then its controls on a line of
// their own (ADR-0017, criterion 16).
import { render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, test } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Site } from '../lib/types';
import Locations from './Locations.svelte';

beforeEach(() => {
  app.site = {
    locations_source: 'database',
    locations: [
      { id: 'greenhouse', name: 'Greenhouse', parent: null },
      { id: 'bench', name: 'Bench', parent: 'greenhouse' },
    ],
  } as unknown as Site;
});

afterEach(() => {
  app.site = null;
});

const item = (name: string) =>
  screen.getByRole('button', { name: `Edit ${name}` }).closest('li') as HTMLLIElement;
const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ').trim();

test('shows the id in brackets after the name, and the parent after that', () => {
  render(Locations);
  expect(text(item('Greenhouse').children[0]!)).toBe('Greenhouse [greenhouse]');
  expect(text(item('Bench').children[0]!)).toBe('Bench [bench] in Greenhouse');
});

test('puts the controls on a line of their own, below the name', () => {
  render(Locations);
  const li = item('Greenhouse');
  expect(li.children).toHaveLength(2);
  const [name, controls] = [li.children[0]!, li.children[1]!];
  expect(name.querySelector('button')).toBeNull();
  expect([...controls.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))).toEqual(
    ['Move Greenhouse up', 'Move Greenhouse down', 'Edit Greenhouse', 'Delete Greenhouse'],
  );
});
