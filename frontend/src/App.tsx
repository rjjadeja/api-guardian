import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { lazy, Suspense, useEffect } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes } from 'react-router';
import { ApiError } from './api/problem';
import { session } from './api/session';
import { AuthPage } from './features/auth/AuthPage';
import { ServerGate } from './features/auth/ServerGate';
import { DetectionsPage } from './features/detections/DetectionsPage';
import { EndpointsPage } from './features/endpoints/EndpointsPage';
import { IncidentPage } from './features/incidents/IncidentPage';
import { IncidentsPage } from './features/incidents/IncidentsPage';
import { Shell } from './features/layout/Shell';
import { RecommendationsPage } from './features/recommendations/RecommendationsPage';
import { ServiceLayout } from './features/services/ServiceLayout';
import { ServicesPage } from './features/services/ServicesPage';
import { DetectorsPage } from './features/settings/DetectorsPage';
import { WorkspacePage } from './features/settings/WorkspacePage';
import { SetupPage } from './features/setup/SetupPage';
import { SimulatorPage } from './features/simulator/SimulatorPage';
import { EmptyState, LoadingRows } from './ui/States';

// The chart library is the largest dependency, so the first screens do not wait for it.
const HealthPage = lazy(() =>
  import('./features/health/HealthPage').then((module) => ({ default: module.HealthPage })),
);

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 5000,
        retry: (failures, error) =>
          failures < 2 && error instanceof ApiError && (error.status === 0 || error.status >= 500),
      },
    },
  });
}

export function App({ client }: { client: QueryClient }) {
  return (
    <QueryClientProvider client={client}>
      <ServerGate>
        <SessionRestorer />
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </ServerGate>
    </QueryClientProvider>
  );
}

function SessionRestorer() {
  useEffect(() => {
    // When the server cannot be reached the token is kept, so a reload can try again.
    session.restore().catch(() => {
      if (session.get().status === 'restoring') session.pause();
    });
  }, []);
  return null;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="login" element={<AuthPage mode="login" />} />
      <Route path="signup" element={<AuthPage mode="signup" />} />
      <Route element={<Shell />}>
        <Route index element={<Navigate to="/services" replace />} />
        <Route path="services" element={<ServicesPage />} />
        <Route path="services/:serviceId" element={<ServiceLayout />}>
          <Route
            index
            element={
              <Suspense fallback={<LoadingRows />}>
                <HealthPage />
              </Suspense>
            }
          />
          <Route path="endpoints" element={<EndpointsPage />} />
          <Route path="recommendations" element={<RecommendationsPage />} />
          <Route path="setup" element={<SetupPage />} />
          <Route path="settings" element={<DetectorsPage />} />
        </Route>
        <Route path="detections" element={<DetectionsPage />} />
        <Route path="incidents" element={<IncidentsPage />} />
        <Route path="incidents/:incidentId" element={<IncidentPage />} />
        <Route path="simulator" element={<SimulatorPage />} />
        <Route path="settings" element={<WorkspacePage />} />
        <Route
          path="*"
          element={
            <EmptyState
              title="This page does not exist"
              action={<Link to="/services">Go to services</Link>}
            />
          }
        />
      </Route>
    </Routes>
  );
}
