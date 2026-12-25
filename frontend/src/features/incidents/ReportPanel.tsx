import { FileText } from 'lucide-react';
import { useMemo, type ReactNode } from 'react';
import { useCreateReport } from '../../api/queries';
import type { IncidentDetail, Report, ReportEvidence } from '../../api/types';
import { formatExpected, formatValue } from '../../lib/format';
import { metricLabel } from '../../lib/labels';
import { formatDateTime, formatTime, formatUtc } from '../../lib/time';
import { Button } from '../../ui/Button';
import { SubjectLabel } from '../../ui/Marks';
import { RangeBar } from '../../ui/RangeBar';
import { EmptyState, ErrorNotice } from '../../ui/States';
import { useCan } from '../auth/useSession';

const FALLBACK: Record<NonNullable<Report['fallback_reason']>, string> = {
  NOT_CONFIGURED: 'no language model is configured',
  TIMEOUT: 'the language model took too long',
  PROVIDER_ERROR: 'the language model was not available',
  INVALID_OUTPUT: 'the output of the language model did not pass the checks',
  RATE_LIMITED: 'the limit for language model requests was reached',
};

const CONFIDENCE = { LOW: 'Low', MEDIUM: 'Medium', HIGH: 'High' } as const;

export function reportOrigin(report: Report): string {
  if (report.source === 'LLM') {
    return `Written by a language model${report.model ? ` (${report.model})` : ''}. Statements and figures were checked against the evidence.`;
  }
  const reason = report.fallback_reason ? `, because ${FALLBACK[report.fallback_reason]}` : '';
  return `Written from a template${reason}.`;
}

export function ReportPanel({ incident }: { incident: IncidentDetail }) {
  const mayWrite = useCan('triage');
  const create = useCreateReport(incident.id);
  const { report } = incident;

  return (
    <section className="panel report" aria-label="Investigation report">
      <div className="panel__head">
        <h2>Investigation report</h2>
        {report && mayWrite && (
          <Button
            small
            busy={create.isPending}
            onClick={() => {
              create.mutate(!report.outdated);
            }}
          >
            {create.isPending ? 'Writing' : report.outdated ? 'Update' : 'Write again'}
          </Button>
        )}
      </div>
      {create.error && (
        <div className="panel__body">
          <ErrorNotice error={create.error} />
        </div>
      )}
      {create.isPending && (
        <p className="report__progress" role="status">
          Writing the report. This can take up to 20 seconds.
        </p>
      )}
      {report ? (
        <ReportView report={report} />
      ) : (
        <EmptyState
          icon={FileText}
          title="No report yet"
          action={
            mayWrite && (
              <Button
                variant="primary"
                busy={create.isPending}
                onClick={() => {
                  create.mutate(false);
                }}
              >
                Write the report
              </Button>
            )
          }
        >
          {mayWrite
            ? 'A first draft of what happened and what to check next. Every statement points to its evidence.'
            : 'Analysts and admins can write one.'}
        </EmptyState>
      )}
    </section>
  );
}

function ReportView({ report }: { report: Report }) {
  const { content } = report;
  const evidence = useMemo(
    () => new Map(report.evidence.map((item) => [item.id, item])),
    [report.evidence],
  );
  return (
    <div className="report__body">
      <p className="report__summary">{content.summary}</p>
      <p className="muted small">
        {reportOrigin(report)} {formatDateTime(report.generated_at)}.
        {report.outdated && ' The incident has changed since then.'}
      </p>
      <Section title="What happened">
        {content.what_happened.map((item) => (
          <Statement key={item.text} ids={item.evidence_ids} evidence={evidence}>
            <p>{item.text}</p>
          </Statement>
        ))}
      </Section>
      <Section title="What the evidence shows">
        {content.evidence_shows.map((item) => (
          <Statement key={item.text} ids={item.evidence_ids} evidence={evidence}>
            <p>{item.text}</p>
          </Statement>
        ))}
      </Section>
      <Section title="Likely causes">
        {content.likely_causes.map((cause) => (
          <Statement key={cause.rank} ids={cause.evidence_ids} evidence={evidence}>
            <h4>
              {cause.rank}. {cause.cause}
            </h4>
            <p>{cause.reasoning}</p>
            <p className="muted small">{CONFIDENCE[cause.confidence]} confidence</p>
          </Statement>
        ))}
      </Section>
      <section>
        <h3>Check next</h3>
        <ol className="report__checks">
          {content.next_checks.map((check) => (
            <li key={check}>{check}</li>
          ))}
        </ol>
      </section>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3>{title}</h3>
      {children}
    </section>
  );
}

interface StatementProps {
  ids: string[];
  evidence: Map<string, ReportEvidence>;
  children: ReactNode;
}

/** A statement on the left and the evidence it cites on the right. */
function Statement({ ids, evidence, children }: StatementProps) {
  return (
    <div className="statement">
      <div>{children}</div>
      <ul aria-label="Evidence">
        {ids.map((id) => {
          const item = evidence.get(id);
          return (
            <li key={id} className="evidence">
              {item ? <EvidenceCard item={item} /> : `${id} is not available`}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function EvidenceCard({ item }: { item: ReportEvidence }) {
  const expected = formatExpected(item.expected_low, item.expected_high, item.unit);
  return (
    <>
      <div className="evidence__head">
        <span className="evidence__id">{item.id}</span>
        <SubjectLabel label={item.subject} />
        <time dateTime={item.at} title={formatUtc(item.at)}>
          {formatTime(item.at)}
        </time>
      </div>
      {item.observed === null ? (
        <p className="small">{item.text}</p>
      ) : (
        <>
          <p className="small" title={item.text}>
            <strong>{formatValue(item.observed, item.unit)}</strong>{' '}
            {item.metric && <span className="muted">{metricLabel(item.metric)}</span>}
            {expected && <span className="muted">, usually {expected}</span>}
          </p>
          <RangeBar
            observed={item.observed}
            low={item.expected_low}
            high={item.expected_high}
            unit={item.unit}
          />
        </>
      )}
    </>
  );
}
