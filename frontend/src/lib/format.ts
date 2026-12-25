import type { Detection, Detector } from '../api/types';

const whole = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 });
const oneDecimal = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 });
const twoDecimals = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 });
const compact = new Intl.NumberFormat('en-GB', { notation: 'compact', maximumFractionDigits: 1 });

export type Unit = Detection['unit'] | Detector['unit'];

export const NONE = '–';

export function formatNumber(value: number | null): string {
  if (value === null) return NONE;
  return Math.abs(value) < 10 ? oneDecimal.format(value) : whole.format(value);
}

export function formatCompact(value: number): string {
  return Math.abs(value) < 10_000 ? whole.format(value) : compact.format(value);
}

export function formatRatio(value: number | null): string {
  if (value === null) return NONE;
  const percent = value * 100;
  if (percent > 0 && percent < 0.1) return '<0.1%';
  return `${percent < 10 ? oneDecimal.format(percent) : whole.format(percent)}%`;
}

export function formatMs(value: number | null): string {
  if (value === null) return NONE;
  if (value >= 1000) return `${twoDecimals.format(value / 1000)} s`;
  return `${value < 10 ? oneDecimal.format(value) : whole.format(value)} ms`;
}

export function formatValue(value: number | null, unit: string | null): string {
  if (value === null) return NONE;
  switch (unit) {
    case 'ratio':
      return formatRatio(value);
    case 'ms':
      return formatMs(value);
    case 'days':
      return `${formatNumber(value)} ${value === 1 ? 'day' : 'days'}`;
    case 'score':
    case 'z':
      return twoDecimals.format(value);
    default:
      return formatNumber(value);
  }
}

export function formatExpected(
  low: number | null,
  high: number | null,
  unit: string | null,
): string | null {
  if (low === null && high === null) return null;
  if (low === null) return `up to ${formatValue(high, unit)}`;
  if (high === null) return `at least ${formatValue(low, unit)}`;
  return `${formatValue(low, unit)} to ${formatValue(high, unit)}`;
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${whole.format(count)} ${count === 1 ? one : many}`;
}
