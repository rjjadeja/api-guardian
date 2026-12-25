const MINUTE = 60_000;

const time = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });
const day = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' });
const full = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

export const formatTime = (value: string | number) => time.format(new Date(value));
export const formatDay = (value: string | number) => day.format(new Date(value));
export const formatDateTime = (value: string | number) => full.format(new Date(value));

/** "14:05" today, "3 Jan, 14:05" on other days. */
export function formatMoment(value: string, now = Date.now()): string {
  const sameDay = new Date(value).toDateString() === new Date(now).toDateString();
  return sameDay ? formatTime(value) : `${formatDay(value)}, ${formatTime(value)}`;
}

export function formatUtc(value: string): string {
  return `${new Date(value).toISOString().slice(0, 19).replace('T', ' ')} UTC`;
}

export function formatDuration(ms: number): string {
  const minutes = Math.max(0, Math.round(ms / MINUTE));
  if (minutes < 1) return 'under 1 min';
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
  return `${Math.floor(hours / 24)} days`;
}

export function formatAgo(value: string, now = Date.now()): string {
  const elapsed = now - Date.parse(value);
  return elapsed < MINUTE ? 'just now' : `${formatDuration(elapsed)} ago`;
}

export const between = (from: string, to: string) => Date.parse(to) - Date.parse(from);
