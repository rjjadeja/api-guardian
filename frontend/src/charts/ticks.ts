const MINUTE = 60_000;
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720, 1440].map(
  (minutes) => minutes * MINUTE,
);

/** Round local times between two moments, at most `maximum` of them. */
export function timeTicks(from: number, to: number, maximum = 7): number[] {
  const step = STEPS.find((candidate) => (to - from) / candidate <= maximum) ?? 1440 * MINUTE;
  const offset = new Date(from).getTimezoneOffset() * MINUTE;
  const ticks: number[] = [];
  for (let at = Math.ceil((from - offset) / step) * step + offset; at <= to; at += step) {
    ticks.push(at);
  }
  return ticks;
}
