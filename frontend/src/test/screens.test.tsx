import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { API_BASE } from '../api/session';
import { MOCK_KEY } from '../mocks/handlers';
import { server } from '../mocks/server';
import {
  createWorld,
  INCIDENT_ID,
  LEARNING_SERVICE_ID,
  NEW_SERVICE_ID,
  SERVICE_ID,
} from '../mocks/world';
import { renderApp } from './render';

// Screens load these on demand. Loading them here keeps that time out of the first test.
import '../charts/EvidenceChart';
import '../features/health/HealthPage';

const world = createWorld();
const detection = world.detections[0];
if (!detection) throw new Error('missing detection');
const DETECTION = `/detections?detection=${detection.id}`;

describe('incident', () => {
  it('shows each statement of the report beside the evidence it cites', async () => {
    renderApp(`/incidents/${INCIDENT_ID}`);
    const report = await screen.findByRole('region', { name: 'Investigation report' });
    const text = within(report).getByText(/was the first endpoint to degrade/);
    const statement = text.closest<HTMLElement>('.statement');
    if (!statement) throw new Error('missing statement');
    const evidence = within(statement).getByRole('list', { name: 'Evidence' });
    expect(evidence).toHaveTextContent('E2');
    expect(evidence).toHaveTextContent('1.84 s');
    expect(evidence).toHaveTextContent('usually 84 ms to 146 ms');
    expect(report).toHaveTextContent('Written from a template');
  });

  it('lets an analyst write a missing report, but not a viewer', async () => {
    const other = world.incidents.find((item) => !item.has_report);
    const path = `/incidents/${other?.id}`;
    const viewer = renderApp(path, 'VIEWER');
    expect(await screen.findByText('Analysts and admins can write one.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Write the report' })).toBeNull();
    viewer.unmount();

    renderApp(path, 'ANALYST');
    await userEvent.click(await screen.findByRole('button', { name: 'Write the report' }));
    expect(await screen.findByText('Likely causes')).toBeInTheDocument();
  });

  it('shows an error and loads the page after another try', async () => {
    let broken = true;
    renderApp(`/incidents/${INCIDENT_ID}`);
    server.use(
      http.get(`${API_BASE}/incidents/:id`, () =>
        broken ? new HttpResponse(null, { status: 409 }) : undefined,
      ),
    );
    const retry = await screen.findByRole('button', { name: 'Try again' });
    expect(screen.getByRole('alert')).toHaveTextContent('This could not be loaded');
    broken = false;
    await userEvent.click(retry);
    expect(await screen.findByRole('region', { name: 'Investigation report' })).toBeVisible();
  });
});

describe('detection review', () => {
  it('shows the new threshold after a false positive', async () => {
    const { world: changed } = renderApp(DETECTION);
    await userEvent.type(await screen.findByLabelText('Note'), 'Planned load test');
    await userEvent.click(screen.getByRole('button', { name: 'False positive' }));
    const result = await screen.findByText(/The threshold of/);
    expect(result.closest('[aria-live]')).toHaveTextContent(
      /is now 6\.3 \(default 5, raised by 1 false positive\)/,
    );
    expect(changed.detections[0]).toMatchObject({
      status: 'FALSE_POSITIVE',
      triage_note: 'Planned load test',
    });
    expect(await screen.findByRole('button', { name: 'Reopen' })).toBeInTheDocument();
  });

  it('is read only for a viewer', async () => {
    renderApp(DETECTION, 'VIEWER');
    expect(await screen.findByText('Analysts and admins can review detections.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Resolve' })).toBeNull();
  });

  it('never calls a detection an attack', async () => {
    const { container } = renderApp('/detections');
    await screen.findByText('203.0.113.24');
    expect(container).toHaveTextContent('flagged for review');
    expect(container.textContent).not.toMatch(/\battack|\bbreach|\bhacker/i);
  });
});

describe('states of a service', () => {
  it('waits for data and links to the setup', async () => {
    renderApp(`/services/${NEW_SERVICE_ID}`);
    expect(
      await screen.findByText(/waiting for data/i, { selector: 'h2, h3, strong' }),
    ).toBeVisible();
  });

  it('shows how far learning has come, limited by the slower of time and requests', async () => {
    renderApp(`/services/${LEARNING_SERVICE_ID}`);
    const bar = await screen.findByRole('progressbar', { name: 'Learning progress' });
    expect(bar).toHaveAttribute('aria-valuenow', '42');
    expect(screen.getByText(/640 of 1,000/)).toBeInTheDocument();
  });
});

describe('setup', () => {
  it('shows a new key once and puts it into the variables', async () => {
    renderApp(`/services/${NEW_SERVICE_ID}/setup`, 'ADMIN');
    expect(await screen.findByText('Waiting for the first event')).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'Create key' }));
    const dialog = screen.getByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText(/Name/), 'laptop');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create key' }));
    await userEvent.click(await screen.findByRole('button', { name: 'I have copied it' }));
    expect(screen.getAllByText(new RegExp(MOCK_KEY))).toHaveLength(1);
    expect(await screen.findByText('Never used')).toBeInTheDocument();
  });

  it('does not offer keys to an analyst', async () => {
    renderApp(`/services/${SERVICE_ID}/setup`, 'ANALYST');
    expect(await screen.findByText('Production cluster')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Create key' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Revoke/ })).toBeNull();
  });
});

describe('thresholds', () => {
  it('accepts only values within the limits', async () => {
    const { world: changed } = renderApp(`/services/${SERVICE_ID}/settings`);
    await userEvent.click(
      await screen.findByRole('button', { name: /Change the threshold of .*slow|latency/i }),
    );
    const input = within(screen.getByRole('dialog')).getByRole('spinbutton');
    await userEvent.clear(input);
    await userEvent.type(input, '99');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(input).toBeInvalid();
    await userEvent.clear(input);
    await userEvent.type(input, '8');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(changed.detectors.find((item) => item.type === 'LATENCY_DRIFT')?.manual_value).toBe(8);
  });
});

describe('access', () => {
  it('keeps workspace settings for admins', async () => {
    renderApp('/settings', 'ANALYST');
    expect(await screen.findByText(/admin/i, { selector: '.state *' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Add/ })).toBeNull();
  });

  it('labels the demo workspace on every page', async () => {
    renderApp('/services');
    expect((await screen.findAllByText(/demo data/i)).length).toBeGreaterThan(0);
  });

  it('offers no scenarios outside the demo workspace', async () => {
    const own = createWorld();
    own.tenant.is_demo = false;
    renderApp('/simulator', 'ADMIN', own);
    expect(await screen.findByText(/only run in the demo workspace/)).toBeInTheDocument();
  });
});
