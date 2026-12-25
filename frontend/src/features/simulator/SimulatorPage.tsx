import { Check, CircleDashed, Play } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import {
  useCancelRun,
  useDetections,
  useRuns,
  useRunScenario,
  useScenarios,
} from '../../api/queries';
import type { Detection, Scenario, ScenarioRun } from '../../api/types';
import { useServiceStream } from '../../api/useServiceStream';
import { detectorText } from '../../lib/labels';
import { formatDuration, formatTime } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { Button } from '../../ui/Button';
import { Moment, SubjectLabel } from '../../ui/Marks';
import { Panel } from '../../ui/Panel';
import { ErrorNotice, PermissionState, QueryView } from '../../ui/States';
import { useCan, useIdentity } from '../auth/useSession';
import { DetectionDrawer } from '../detections/DetectionDrawer';
import { PageHeader } from '../layout/PageHeader';
import { LiveIndicator } from '../services/ServiceLayout';

const RUN_STATE = { RUNNING: 'Running', COMPLETED: 'Completed', CANCELLED: 'Stopped' } as const;

export function SimulatorPage() {
  const { tenant } = useIdentity();
  if (!tenant.is_demo) {
    return (
      <div className="page">
        <PageHeader title="Simulator" />
        <section className="panel">
          <PermissionState>
            Scenarios only run in the demo workspace, so that simulated traffic never mixes with
            yours.
          </PermissionState>
        </section>
      </div>
    );
  }
  return <DemoSimulator />;
}

function DemoSimulator() {
  const scenarios = useScenarios();
  const runs = useRuns();
  const run = useRunScenario();
  const mayRun = useCan('triage');
  const latest = runs.data?.items[0];
  const running = latest?.state === 'RUNNING' ? latest : undefined;
  useServiceStream(latest?.service_id);
  const titles = new Map(scenarios.data?.items.map((item) => [item.name, item.title]));

  return (
    <div className="page">
      <PageHeader
        title="Simulator"
        description="Replay a situation on the demo service and watch what gets flagged. All of this traffic is simulated."
        actions={<LiveIndicator serviceId={latest?.service_id} />}
      />
      {run.error && <ErrorNotice error={run.error} />}
      {latest && <RunPanel key={latest.id} run={latest} title={titles.get(latest.scenario)} />}
      <Panel title="Scenarios" flush>
        <QueryView query={scenarios}>
          {({ items }) => (
            <ul className="scenarios">
              {items.map((scenario) => (
                <ScenarioItem
                  key={scenario.name}
                  scenario={scenario}
                  running={running?.scenario === scenario.name}
                  disabled={!mayRun || running !== undefined || run.isPending}
                  onRun={() => {
                    run.mutate(scenario.name);
                  }}
                />
              ))}
            </ul>
          )}
        </QueryView>
      </Panel>
      {runs.data && runs.data.items.length > 1 && (
        <Panel title="Earlier runs" flush>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>State</th>
                  <th>Started</th>
                  <th className="right">Seed</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.items.slice(1).map((item) => (
                  <tr key={item.id}>
                    <td>{titles.get(item.scenario) ?? item.scenario}</td>
                    <td>{RUN_STATE[item.state]}</td>
                    <td>
                      <Moment at={item.started_at} />
                    </td>
                    <td className="right">{item.seed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
      <DetectionDrawer />
    </div>
  );
}

interface ItemProps {
  scenario: Scenario;
  running: boolean;
  disabled: boolean;
  onRun: () => void;
}

function ScenarioItem({ scenario, running, disabled, onRun }: ItemProps) {
  return (
    <li>
      <div>
        <h3>{scenario.title}</h3>
        <p className="muted">{scenario.description}</p>
        <p className="row small tight">
          <span className="muted">{scenario.duration_minutes} min, expects</span>
          {scenario.expected_types.length === 0 ? (
            <span className="tag">nothing flagged</span>
          ) : (
            scenario.expected_types.map((type) => (
              <span key={type} className="tag">
                {detectorText[type].label}
              </span>
            ))
          )}
        </p>
      </div>
      <Button small disabled={disabled} aria-label={`Run ${scenario.title}`} onClick={onRun}>
        <Play size={12} aria-hidden />
        {running ? 'Running' : 'Run'}
      </Button>
    </li>
  );
}

/** A detection answers a label when type, variant and subject agree. */
export function matchLabel(
  label: ScenarioRun['expected'][number],
  detections: Detection[],
): Detection | undefined {
  return detections.find(
    (detection) =>
      detection.type === label.type &&
      detection.variant === label.variant &&
      detection.subject.kind === label.subject_kind &&
      (label.subject === '' ||
        detection.subject.label === label.subject ||
        detection.subject.key === label.subject),
  );
}

/** The incident of what this run was expected to cause, never one that an earlier run left behind. */
export function incidentOfRun(run: ScenarioRun, detections: Detection[]): string | undefined {
  const matches = run.expected.map((label) => matchLabel(label, detections));
  return matches.find((detection) => detection?.incident_id)?.incident_id ?? undefined;
}

function RunPanel({ run, title }: { run: ScenarioRun; title?: string }) {
  const params = useQueryParams();
  const cancel = useCancelRun();
  const mayCancel = useCan('triage');
  const detections = useDetections({ page: 1, pageSize: 100, serviceId: run.service_id });
  const isRunning = run.state === 'RUNNING';
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!isRunning) return;
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, [isRunning]);

  const start = Date.parse(run.started_at);
  const end = Date.parse(run.ends_at);
  const progress = Math.round(Math.min(1, Math.max(0, (now - start) / (end - start))) * 100);
  const recent = (detections.data?.items ?? []).filter(
    (detection) => Date.parse(detection.last_window_end) >= start,
  );
  const incidentId = incidentOfRun(run, recent);

  return (
    <Panel
      title={
        <>
          {title ?? run.scenario} <span className="tag">{RUN_STATE[run.state]}</span>
        </>
      }
      aside={
        <span className="row">
          {incidentId && <Link to={`/incidents/${incidentId}`}>Open the incident</Link>}
          {isRunning && mayCancel && (
            <Button
              small
              busy={cancel.isPending}
              onClick={() => {
                cancel.mutate(run.id);
              }}
            >
              Stop
            </Button>
          )}
        </span>
      }
    >
      <div className="stack">
        {isRunning && (
          <div>
            <div
              className="progress"
              role="progressbar"
              aria-label="Scenario progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progress}
            >
              <span style={{ width: `${progress}%` }} />
            </div>
            <p className="muted small num">
              {formatDuration(Math.max(0, end - now))} left, ends {formatTime(run.ends_at)}
            </p>
          </div>
        )}
        {run.expected.length === 0 ? (
          <p>Nothing should be flagged during this scenario.</p>
        ) : (
          <ul className="expected">
            {run.expected.map((label) => {
              const found = matchLabel(label, recent);
              return (
                <li key={`${label.type}${label.variant}${label.subject}`}>
                  {found ? (
                    <Check size={16} className="expected__found" aria-hidden />
                  ) : (
                    <CircleDashed size={16} aria-hidden />
                  )}
                  <span>
                    <strong>{detectorText[label.type].label}</strong>{' '}
                    {label.subject && <SubjectLabel label={label.subject} />}
                  </span>
                  {found ? (
                    <button
                      type="button"
                      className="link-button small"
                      onClick={() => {
                        params.update({ detection: found.id });
                      }}
                    >
                      Flagged {formatTime(found.detected_at)}
                    </button>
                  ) : (
                    <span className="muted small">{isRunning ? 'Expected' : 'Not flagged'}</span>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {isRunning && run.expected.length > 0 && (
          <p className="muted small">
            Detection needs a few minutes, because it compares windows of 5 to 15 minutes.
          </p>
        )}
      </div>
    </Panel>
  );
}
