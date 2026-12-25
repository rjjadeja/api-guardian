import { Gauge } from 'lucide-react';
import { useRecommendations } from '../../api/queries';
import type { Recommendation } from '../../api/types';
import { formatNumber, plural } from '../../lib/format';
import { useQueryParams } from '../../lib/useQueryParams';
import { Segmented } from '../../ui/Field';
import { EndpointName, Moment, SubjectLabel } from '../../ui/Marks';
import { Pagination } from '../../ui/Pagination';
import { Panel } from '../../ui/Panel';
import { EmptyState, QueryView } from '../../ui/States';
import { useCurrentService } from '../services/ServiceLayout';
import { LimitScale } from './LimitScale';

const KINDS = [
  { value: 'ENDPOINT', label: 'Per endpoint' },
  { value: 'CLIENT', label: 'Per client' },
] as const;
const CONFIDENCE = { LOW: 'Low', MEDIUM: 'Medium', HIGH: 'High' } as const;

export function RecommendationsPage() {
  const service = useCurrentService();
  const params = useQueryParams();
  const kind = params.oneOf('kind', ['ENDPOINT', 'CLIENT']) ?? 'ENDPOINT';
  const recommendations = useRecommendations(service.id, kind, params.positive('page') ?? 1);

  return (
    <div className="stack">
      <div className="row spread">
        <Segmented
          label="Limits"
          value={kind}
          options={[...KINDS]}
          onChange={(value) => {
            params.update({ kind: value === 'ENDPOINT' ? null : value });
          }}
        />
        <p className="muted small">
          Requests per minute of one client. The limit leaves room above the 99.5th percentile.
        </p>
      </div>
      <QueryView query={recommendations}>
        {(page) => (
          <>
            <section className="panel" aria-label="Recommended limits">
              {page.items.length === 0 ? (
                <EmptyState icon={Gauge} title="No recommendation yet">
                  A limit is only suggested after at least a day of traffic with enough samples.
                  Until then, any number would be a guess.
                </EmptyState>
              ) : (
                <>
                  <ul className={recommendations.isPlaceholderData ? 'limits stale' : 'limits'}>
                    {page.items.map((item) => (
                      <Limit key={item.id} item={item} />
                    ))}
                  </ul>
                  <Pagination
                    info={page}
                    onPage={(next) => {
                      params.update({ page: String(next) }, { keepPage: true });
                    }}
                  />
                </>
              )}
            </section>
            {kind === 'ENDPOINT' && page.insufficient_data.length > 0 && (
              <Panel title="Not enough data yet">
                <ul className="stack-s">
                  {page.insufficient_data.map((endpoint) => (
                    <li key={endpoint.endpoint_id}>
                      <EndpointName method={endpoint.method} route={endpoint.route} />
                    </li>
                  ))}
                </ul>
              </Panel>
            )}
          </>
        )}
      </QueryView>
    </div>
  );
}

function Limit({ item }: { item: Recommendation }) {
  return (
    <li>
      <div className="limits__subject">
        <SubjectLabel label={item.subject.label} />
        <p className="muted small">
          {CONFIDENCE[item.confidence]} confidence: {plural(item.days_covered, 'day')},{' '}
          {plural(item.client_minutes, 'sample')}
          {item.subject.kind === 'ENDPOINT' && `, ${plural(item.distinct_clients, 'client')}`}
        </p>
      </div>
      <div className="limits__number">
        <strong>{formatNumber(item.limit_per_minute)}</strong>
        <span className="muted small">per min, burst {formatNumber(item.burst)}</span>
      </div>
      <LimitScale item={item} />
      <div className="limits__why">
        <p>{item.explanation}</p>
        <p className="muted small">
          {item.explanation_source === 'LLM'
            ? 'Text by a language model, numbers calculated. '
            : 'Text from a template. '}
          Updated <Moment at={item.computed_at} />
        </p>
      </div>
    </li>
  );
}
