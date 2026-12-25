/** A path through the values from left to right, with breaks where a value is missing. */
export function sparklinePath(values: (number | null)[], width: number, height: number): string {
  const highest = Math.max(1, ...values.map((value) => value ?? 0));
  const step = width / Math.max(1, values.length - 1);
  let pen = 'M';
  return values
    .flatMap((value, index) => {
      if (value === null) {
        pen = 'M';
        return [];
      }
      // One unit of room keeps the line inside the picture.
      const y = height - 1 - (value / highest) * (height - 2);
      const command = `${pen}${(index * step).toFixed(1)} ${y.toFixed(1)}`;
      pen = 'L';
      return [command];
    })
    .join('');
}
