import { expect, it } from 'vitest';
import { sparklinePath } from './sparkline';

it('starts a new line after a missing value', () => {
  expect(sparklinePath([0, 10, null, 10], 30, 12)).toBe('M0.0 11.0L10.0 1.0M30.0 1.0');
});

it('draws a flat line at the bottom without traffic', () => {
  expect(sparklinePath([0, 0], 10, 12)).toBe('M0.0 11.0L10.0 11.0');
});
