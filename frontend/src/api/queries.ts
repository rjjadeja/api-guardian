import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import { api, unwrap } from './client';
import type {
  DetectionStatus,
  DetectorType,
  Endpoint,
  EndpointUpdate,
  Environment,
  Incident,
  IncidentDetail,
  IncidentState,
  Role,
  ScenarioName,
  Service,
  Severity,
} from './types';
import { session } from './session';
import { useStreamLive } from './liveness';

export const PAGE_SIZE = 20;

export type MetricStep = 60 | 300 | 900 | 3600;
export interface MetricRange {
  hours: number;
  step: MetricStep;
  endpoint: number | null;
}
export interface DetectionFilters {
  page: number;
  serviceId?: string;
  type?: DetectorType;
  severity?: Severity;
  status?: DetectionStatus;
  endpointId?: number;
  incidentId?: string;
  hours?: number;
  pageSize?: number;
}
export interface IncidentFilters {
  page: number;
  serviceId?: string;
  severity?: Severity;
  state?: IncidentState;
}
export interface EndpointFilters {
  page: number;
  q?: string;
  method?: Endpoint['method'];
  flag?: 'exposed' | 'new' | 'quiet' | 'sensitive' | 'undocumented';
  sort: 'route' | '-last_seen_at' | '-requests_24h';
}

export const keys = {
  services: ['services'] as const,
  serviceList: (page: number) => ['services', page] as const,
  /** Everything that belongs to one service. */
  service: (id: string) => ['service', id] as const,
  serviceDetail: (id: string) => ['service', id, 'detail'] as const,
  health: (id: string) => ['service', id, 'health'] as const,
  allMetrics: (id: string) => ['service', id, 'metrics'] as const,
  metrics: (id: string, range: MetricRange) => ['service', id, 'metrics', range] as const,
  allEndpoints: (id: string) => ['service', id, 'endpoints'] as const,
  detectors: (id: string) => ['service', id, 'detectors'] as const,
  ingestKeys: (id: string) => ['service', id, 'keys'] as const,
  detections: ['detections'] as const,
  detection: (id: string) => ['detections', 'detail', id] as const,
  incidents: ['incidents'] as const,
  incident: (id: string) => ['incidents', 'detail', id] as const,
  users: ['users'] as const,
  scenarios: ['simulator', 'scenarios'] as const,
  runs: ['simulator', 'runs'] as const,
};

/** The stream brings updates. Polling is the safety net, and it is faster while there is no stream. */
function usePolling(serviceId?: string): number {
  return useStreamLive(serviceId) ? 60_000 : 15_000;
}

const paging = (page: number, pageSize = PAGE_SIZE) => ({ page, page_size: pageSize });
const list = <T>(value: T | undefined): T[] | undefined =>
  value === undefined ? undefined : [value];
const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();

/* Services */

export function useServices(page = 1, pageSize = PAGE_SIZE) {
  return useQuery({
    queryKey: [...keys.serviceList(page), pageSize],
    queryFn: () => unwrap(api.GET('/services', { params: { query: paging(page, pageSize) } })),
    refetchInterval: 30_000,
    placeholderData: keepPreviousData,
  });
}

export function useService(id: string) {
  return useQuery({
    queryKey: keys.serviceDetail(id),
    queryFn: () =>
      unwrap(api.GET('/services/{service_id}', { params: { path: { service_id: id } } })),
    // The setup screen waits for the first event, so a silent service is checked more often.
    refetchInterval: (query) => (query.state.data?.first_event_at ? 60_000 : 5000),
  });
}

export function useCreateService() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; environment: Environment }) =>
      unwrap(api.POST('/services', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.services }),
  });
}

export function useUpdateService(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { name?: string; environment?: Environment }) =>
      unwrap(api.PATCH('/services/{service_id}', { params: { path: { service_id: id } }, body })),
    onSuccess: (service: Service) => {
      client.setQueryData(keys.serviceDetail(id), service);
      return client.invalidateQueries({ queryKey: keys.services });
    },
  });
}

export function useDeleteService(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(api.DELETE('/services/{service_id}', { params: { path: { service_id: id } } })),
    onSuccess: () => {
      client.removeQueries({ queryKey: keys.service(id) });
      return Promise.all(
        [keys.services, keys.detections, keys.incidents].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      );
    },
  });
}

/* Ingestion keys */

export function useIngestKeys(serviceId: string, page: number) {
  return useQuery({
    queryKey: [...keys.ingestKeys(serviceId), page],
    queryFn: () =>
      unwrap(
        api.GET('/services/{service_id}/keys', {
          params: { path: { service_id: serviceId }, query: paging(page) },
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useCreateIngestKey(serviceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      unwrap(
        api.POST('/services/{service_id}/keys', {
          params: { path: { service_id: serviceId } },
          body: { name },
        }),
      ),
    // The complete key is shown once and should not stay in memory after the dialog is closed.
    gcTime: 0,
    onSuccess: () => client.invalidateQueries({ queryKey: keys.ingestKeys(serviceId) }),
  });
}

export function useRevokeIngestKey(serviceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (keyId: string) =>
      unwrap(
        api.DELETE('/services/{service_id}/keys/{key_id}', {
          params: { path: { service_id: serviceId, key_id: keyId } },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.ingestKeys(serviceId) }),
  });
}

/* Health and metrics */

export function useHealth(serviceId: string) {
  const refetchInterval = usePolling(serviceId);
  return useQuery({
    queryKey: keys.health(serviceId),
    queryFn: () =>
      unwrap(
        api.GET('/services/{service_id}/health', { params: { path: { service_id: serviceId } } }),
      ),
    refetchInterval,
  });
}

export function useMetrics(serviceId: string, range: MetricRange) {
  const refetchInterval = usePolling(serviceId);
  return useQuery({
    queryKey: keys.metrics(serviceId, range),
    queryFn: () =>
      unwrap(
        api.GET('/services/{service_id}/metrics', {
          params: {
            path: { service_id: serviceId },
            query: {
              from: hoursAgo(range.hours),
              step: range.step,
              endpoint: range.endpoint ?? undefined,
            },
          },
        }),
      ),
    refetchInterval,
    placeholderData: keepPreviousData,
  });
}

/* Endpoints */

export function useEndpoints(serviceId: string, filters: EndpointFilters, pageSize = PAGE_SIZE) {
  return useQuery({
    queryKey: [...keys.allEndpoints(serviceId), filters, pageSize],
    queryFn: () =>
      unwrap(
        api.GET('/services/{service_id}/endpoints', {
          params: {
            path: { service_id: serviceId },
            query: {
              ...paging(filters.page, pageSize),
              q: filters.q || undefined,
              method: filters.method,
              flag: filters.flag,
              sort: filters.sort,
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  });
}

export function useUpdateEndpoint(serviceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: EndpointUpdate & { id: number }) =>
      unwrap(
        api.PATCH('/endpoints/{endpoint_id}', { params: { path: { endpoint_id: id } }, body }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.allEndpoints(serviceId) }),
  });
}

/* Detections */

export function useDetections(filters: DetectionFilters) {
  const refetchInterval = usePolling(filters.serviceId);
  return useQuery({
    queryKey: [...keys.detections, 'list', filters],
    queryFn: () =>
      unwrap(
        api.GET('/detections', {
          params: {
            query: {
              ...paging(filters.page, filters.pageSize),
              service_id: filters.serviceId,
              type: list(filters.type),
              severity: list(filters.severity),
              status: list(filters.status),
              endpoint_id: filters.endpointId,
              incident_id: filters.incidentId,
              from: filters.hours ? hoursAgo(filters.hours) : undefined,
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useDetection(id: string) {
  return useQuery({
    queryKey: keys.detection(id),
    queryFn: () =>
      unwrap(api.GET('/detections/{detection_id}', { params: { path: { detection_id: id } } })),
  });
}

export function useTriage(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { status: DetectionStatus; note: string | null }) =>
      unwrap(
        api.PATCH('/detections/{detection_id}', { params: { path: { detection_id: id } }, body }),
      ),
    onSuccess: ({ detection }) => {
      client.setQueryData(keys.detection(id), detection);
      return Promise.all([
        client.invalidateQueries({ queryKey: [...keys.detections, 'list'] }),
        client.invalidateQueries({ queryKey: keys.incidents }),
        client.invalidateQueries({ queryKey: keys.services }),
        client.invalidateQueries({ queryKey: keys.service(detection.service_id) }),
      ]);
    },
  });
}

/* Detectors */

export function useDetectors(serviceId: string) {
  return useQuery({
    queryKey: keys.detectors(serviceId),
    queryFn: () =>
      unwrap(
        api.GET('/services/{service_id}/detectors', {
          params: { path: { service_id: serviceId } },
        }),
      ),
  });
}

export function useUpdateDetector(serviceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ type, manualValue }: { type: DetectorType; manualValue: number | null }) =>
      unwrap(
        api.PATCH('/services/{service_id}/detectors/{detector}', {
          params: { path: { service_id: serviceId, detector: type } },
          body: { manual_value: manualValue },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.detectors(serviceId) }),
  });
}

/* Incidents */

export function useIncidents(filters: IncidentFilters) {
  const refetchInterval = usePolling(filters.serviceId);
  return useQuery({
    queryKey: [...keys.incidents, 'list', filters],
    queryFn: () =>
      unwrap(
        api.GET('/incidents', {
          params: {
            query: {
              ...paging(filters.page),
              service_id: filters.serviceId,
              severity: list(filters.severity),
              state: list(filters.state),
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useIncident(id: string) {
  return useQuery({
    queryKey: keys.incident(id),
    queryFn: () =>
      unwrap(api.GET('/incidents/{incident_id}', { params: { path: { incident_id: id } } })),
    refetchInterval: (query) => (query.state.data?.state === 'ACTIVE' ? 30_000 : false),
  });
}

export function useCreateReport(incidentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (regenerate: boolean) =>
      unwrap(
        api.POST('/incidents/{incident_id}/report', {
          params: { path: { incident_id: incidentId } },
          body: { regenerate },
        }),
      ),
    onSuccess: (report) => {
      client.setQueryData<IncidentDetail>(
        keys.incident(incidentId),
        (incident) => incident && { ...incident, report, has_report: true },
      );
      markReported(client, incidentId);
    },
  });
}

function markReported(client: QueryClient, incidentId: string) {
  client.setQueriesData<{ items: Incident[] }>(
    { queryKey: [...keys.incidents, 'list'] },
    (page) =>
      page && {
        ...page,
        items: page.items.map((item) =>
          item.id === incidentId ? { ...item, has_report: true } : item,
        ),
      },
  );
}

/* Recommendations */

export function useRecommendations(serviceId: string, kind: 'ENDPOINT' | 'CLIENT', page: number) {
  return useQuery({
    queryKey: [...keys.service(serviceId), 'recommendations', kind, page],
    queryFn: () =>
      unwrap(
        api.GET('/services/{service_id}/recommendations', {
          params: {
            path: { service_id: serviceId },
            query: { ...paging(page), subject_kind: kind },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

/* Simulator */

export function useScenarios() {
  return useQuery({
    queryKey: keys.scenarios,
    queryFn: () => unwrap(api.GET('/simulator/scenarios')),
    staleTime: Infinity,
  });
}

export function useRuns() {
  return useQuery({
    queryKey: keys.runs,
    queryFn: () => unwrap(api.GET('/simulator/runs', { params: { query: paging(1, 10) } })),
    refetchInterval: 10_000,
  });
}

export function useRunScenario() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: ScenarioName) =>
      unwrap(api.POST('/simulator/scenarios/{name}/run', { params: { path: { name } }, body: {} })),
    onSettled: () => client.invalidateQueries({ queryKey: keys.runs }),
  });
}

export function useCancelRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (runId: string) =>
      unwrap(api.DELETE('/simulator/runs/{run_id}', { params: { path: { run_id: runId } } })),
    onSettled: () => client.invalidateQueries({ queryKey: keys.runs }),
  });
}

/* Workspace and users */

export function useUpdateTenant() {
  return useMutation({
    mutationFn: (name: string) => unwrap(api.PATCH('/tenant', { body: { name } })),
    onSuccess: (tenant) => {
      session.updateTenant(tenant);
    },
  });
}

export function useUsers(page: number) {
  return useQuery({
    queryKey: [...keys.users, page],
    queryFn: () => unwrap(api.GET('/users', { params: { query: paging(page) } })),
    placeholderData: keepPreviousData,
  });
}

export function useCreateUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; display_name: string; role: Role; password: string }) =>
      unwrap(api.POST('/users', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.users }),
  });
}

export function useUpdateUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string; role?: Role; is_active?: boolean }) =>
      unwrap(api.PATCH('/users/{user_id}', { params: { path: { user_id: id } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.users }),
  });
}

export function useDeleteUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE('/users/{user_id}', { params: { path: { user_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.users }),
  });
}
