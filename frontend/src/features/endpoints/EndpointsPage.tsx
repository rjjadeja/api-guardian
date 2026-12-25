import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { useEndpoints, useUpdateEndpoint, type EndpointFilters } from '../../api/queries';
import type { Endpoint } from '../../api/types';
import { formatCompact, formatMs, formatRatio } from '../../lib/format';
import { formatDateTime } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { FilterSelect, Segmented, Switch } from '../../ui/Field';
import { EndpointName, Moment } from '../../ui/Marks';
import { Pagination } from '../../ui/Pagination';
import { EmptyState, ErrorNotice, QueryView } from '../../ui/States';
import { useCan } from '../auth/useSession';
import { useCurrentService } from '../services/ServiceLayout';

const FLAGS = [
  { value: 'all', label: 'All' },
  { value: 'exposed', label: 'Exposed' },
  { value: 'new', label: 'New' },
  { value: 'quiet', label: 'Quiet' },
  { value: 'sensitive', label: 'Sensitive' },
  { value: 'undocumented', label: 'Undocumented' },
] as const;
type Flag = (typeof FLAGS)[number]['value'];

const FLAG_HELP: Record<Flag, string> = {
  all: 'Every endpoint that has answered at least one request.',
  exposed: 'Answered successfully without credentials and is not marked public.',
  new: 'First seen in the last 7 days, after the learning period.',
  quiet: 'No traffic for longer than the threshold of the detector.',
  sensitive: 'Unusual use of these endpoints is rated one level higher.',
  undocumented: 'Not marked as documented yet.',
};
const METHODS = ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'] as const;
const SORTS = {
  '-requests_24h': 'Most requests',
  '-last_seen_at': 'Last seen',
  route: 'Route',
} as const;

export function EndpointsPage() {
  const service = useCurrentService();
  const params = useQueryParams();
  const flag =
    params.oneOf(
      'flag',
      FLAGS.map((item) => item.value),
    ) ?? 'all';
  const filters: EndpointFilters = {
    page: params.positive('page') ?? 1,
    q: params.text('q'),
    method: params.oneOf('method', METHODS),
    flag: flag === 'all' ? undefined : flag,
    sort: params.oneOf('sort', ['route', '-last_seen_at', '-requests_24h']) ?? '-requests_24h',
  };
  const endpoints = useEndpoints(service.id, filters);
  const update = useUpdateEndpoint(service.id);
  const mayEdit = useCan('triage');
  const filtered = Boolean(filters.q || filters.method || filters.flag);

  return (
    <div className="stack">
      <div className="filters">
        <SearchBox
          value={filters.q ?? ''}
          onChange={(q) => {
            params.update({ q });
          }}
        />
        <Segmented
          label="Show"
          value={flag}
          options={[...FLAGS]}
          onChange={(value) => {
            params.update({ flag: value === 'all' ? null : value });
          }}
        />
        <FilterSelect
          label="Method"
          value={filters.method ?? ''}
          onChange={(event) => {
            params.update({ method: event.target.value });
          }}
        >
          <option value="">Any method</option>
          {METHODS.map((method) => (
            <option key={method}>{method}</option>
          ))}
        </FilterSelect>
        <FilterSelect
          label="Sort by"
          value={filters.sort}
          onChange={(event) => {
            params.update({ sort: event.target.value });
          }}
        >
          {Object.entries(SORTS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </FilterSelect>
      </div>
      <p className="muted small">{FLAG_HELP[flag]}</p>
      {update.error && <ErrorNotice error={update.error} />}
      <section className="panel" aria-label="Endpoints">
        <QueryView query={endpoints}>
          {(page) =>
            page.items.length === 0 ? (
              filtered ? (
                <EmptyState title="No endpoint matches">Change or clear the filters.</EmptyState>
              ) : (
                <EmptyState
                  title="Waiting for data"
                  action={<Link to={`/services/${service.id}/setup`}>Connect this service</Link>}
                >
                  Endpoints are listed as soon as they answer their first request.
                </EmptyState>
              )
            ) : (
              <>
                <div className={`table-wrap ${endpoints.isPlaceholderData ? 'stale' : ''}`}>
                  <table className="table table--rows">
                    <thead>
                      <tr>
                        <th>Endpoint</th>
                        <th>Findings</th>
                        <th className="right">Requests 24 h</th>
                        <th className="right">Server errors</th>
                        <th className="right">p95</th>
                        <th>Last seen</th>
                        <th title="Unusual use is rated one level higher">Sensitive</th>
                        <th title="Known and described">Documented</th>
                        <th title="Meant to answer without credentials">Public</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((endpoint) => (
                        <EndpointRow
                          key={endpoint.id}
                          endpoint={endpoint}
                          readOnly={!mayEdit || update.isPending}
                          onChange={(change) => {
                            update.mutate({ id: endpoint.id, ...change });
                          }}
                        />
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  info={page}
                  onPage={(next) => {
                    params.update({ page: String(next) }, { keepPage: true });
                  }}
                />
              </>
            )
          }
        </QueryView>
      </section>
      {!mayEdit && (
        <p className="muted small">
          Viewers can read the flags. Analysts and admins can change them.
        </p>
      )}
    </div>
  );
}

interface RowProps {
  endpoint: Endpoint;
  readOnly: boolean;
  onChange: (
    change: Partial<Pick<Endpoint, 'is_sensitive' | 'is_documented' | 'is_public'>>,
  ) => void;
}

function EndpointRow({ endpoint, readOnly, onChange }: RowProps) {
  const name = `${endpoint.method} ${endpoint.route}`;
  return (
    <tr>
      <td>
        <Link
          to={`/services/${endpoint.service_id}?endpoint=${endpoint.id}`}
          className="plain-link"
        >
          <EndpointName method={endpoint.method} route={endpoint.route} />
        </Link>
      </td>
      <td>
        <span className="row tight">
          {endpoint.is_exposed && (
            <span
              className="tag tag--critical"
              title={
                endpoint.last_unauth_success_at
                  ? `Last answered without credentials ${formatDateTime(endpoint.last_unauth_success_at)}`
                  : undefined
              }
            >
              Exposed
            </span>
          )}
          {endpoint.is_new && <span className="tag tag--accent">New</span>}
          {endpoint.is_quiet && <span className="tag">Quiet</span>}
        </span>
      </td>
      <td className="right">{formatCompact(endpoint.requests_24h)}</td>
      <td className="right">{formatRatio(endpoint.error_ratio_24h)}</td>
      <td className="right">{formatMs(endpoint.p95_ms_24h)}</td>
      <td title={`First seen ${formatDateTime(endpoint.first_seen_at)}`}>
        <Moment at={endpoint.last_seen_at} />
      </td>
      <td>
        <Switch
          label={`${name} is sensitive`}
          checked={endpoint.is_sensitive}
          disabled={readOnly}
          onChange={(is_sensitive) => {
            onChange({ is_sensitive });
          }}
        />
      </td>
      <td>
        <Switch
          label={`${name} is documented`}
          checked={endpoint.is_documented}
          disabled={readOnly}
          onChange={(is_documented) => {
            onChange({ is_documented });
          }}
        />
      </td>
      <td>
        <Switch
          label={`${name} is public`}
          checked={endpoint.is_public}
          disabled={readOnly}
          onChange={(is_public) => {
            onChange({ is_public });
          }}
        />
      </td>
    </tr>
  );
}

/** Waits for a pause in typing before it asks the server. */
function SearchBox({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => {
    if (text === value) return;
    const timer = setTimeout(() => {
      onChange(text);
    }, 300);
    return () => {
      clearTimeout(timer);
    };
  }, [text, value, onChange]);
  return (
    <input
      type="search"
      className="input input--small search"
      placeholder="Search routes"
      aria-label="Search routes"
      maxLength={200}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
      }}
    />
  );
}
