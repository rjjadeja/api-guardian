import type { Evidence } from '../../api/types';
import { formatNumber } from '../../lib/format';
import { formatMoment } from '../../lib/time';

const ISO = /^\d{4}-\d\d-\d\dT\d\d:\d\d/;

function cell(value: unknown): string {
  if (value === null || value === undefined) return '–';
  if (typeof value === 'number') return formatNumber(value);
  if (typeof value === 'string') return ISO.test(value) ? formatMoment(value) : value;
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  return JSON.stringify(value);
}

type Column = keyof Evidence['rows'][number];

/** What a row is about comes first. The database does not keep the order of the columns. */
const SUBJECTS: Column[] = ['actor', 'endpoint', 'feature'];

function columnsOf(rows: Evidence['rows']): Column[] {
  const names = [...new Set(rows.flatMap((row) => Object.keys(row) as Column[]))];
  return [
    ...SUBJECTS.filter((name) => names.includes(name)),
    ...names.filter((name) => !SUBJECTS.includes(name)),
  ];
}

const heading = (name: string) => {
  const words = name.replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
};

/** The rows behind a value. Each detector stores other columns, so they come from the data. */
export function EvidenceRows({ evidence }: { evidence: Evidence }) {
  const columns = columnsOf(evidence.rows);
  return (
    <section className="stack-s">
      <h3>Data behind the last window, until {formatMoment(evidence.window_end)}</h3>
      <div className="table-wrap boxed">
        <table className="table">
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column}>{heading(column)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {evidence.rows.map((row, index) => (
              <tr key={index}>
                {columns.map((column) => (
                  <td key={column} className="num">
                    {cell(row[column])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
