import type { QueryClient } from '@tanstack/react-query';
import { showToast } from '../ui/toast';
import { keys, type MetricRange } from './queries';
import type { ServerEvent } from './sse';
import type {
  Detection,
  Incident,
  MetricPoint,
  MetricSeries,
  Service,
  StreamDetection,
  StreamIncident,
  StreamMetrics,
  StreamStatus,
} from './types';

/** Puts one stream message into the query cache. */
export function applyServerEvent(client: QueryClient, serviceId: string, event: ServerEvent) {
  let data: unknown;
  try {
    data = JSON.parse(event.data);
  } catch {
    return;
  }
  switch (event.event) {
    case 'metrics':
      applyMetrics(client, serviceId, data as StreamMetrics);
      break;
    case 'detection':
      applyDetection(client, serviceId, data as StreamDetection);
      break;
    case 'incident':
      applyIncident(client, serviceId, data as StreamIncident);
      break;
    case 'status':
      applyStatus(client, serviceId, data as StreamStatus);
      break;
    case 'reset':
      void reloadService(client, serviceId);
      break;
  }
}

export function reloadService(client: QueryClient, serviceId: string) {
  return Promise.all(
    [keys.service(serviceId), keys.services, keys.detections, keys.incidents].map((queryKey) =>
      client.invalidateQueries({ queryKey }),
    ),
  );
}

/**
 * The message has fewer figures than a point of the series. The known ones are shown at once, and
 * a new minute reloads the series, because the minute before it is complete then.
 */
function applyMetrics(client: QueryClient, serviceId: string, update: StreamMetrics) {
  let newMinute = false;
  const queries = client
    .getQueryCache()
    .findAll({ queryKey: keys.allMetrics(serviceId) })
    .filter((query) => {
      const range = query.queryKey[3] as MetricRange;
      return range.step === 60 && range.endpoint === null;
    });
  for (const query of queries) {
    client.setQueryData<MetricSeries>(query.queryKey, (series) => {
      if (!series) return series;
      const points = mergeMinute(series.points, update);
      newMinute ||= points.length > series.points.length;
      return { ...series, points };
    });
  }
  if (newMinute || queries.length === 0) {
    void client.invalidateQueries({ queryKey: keys.allMetrics(serviceId) });
    void client.invalidateQueries({ queryKey: keys.health(serviceId) });
  }
}

export function mergeMinute(points: MetricPoint[], update: StreamMetrics): MetricPoint[] {
  const minute = Date.parse(update.minute);
  const known = {
    request_count: update.request_count,
    count_4xx: update.count_4xx,
    count_5xx: update.error_count,
    p50_ms: update.p50_ms,
    p95_ms: update.p95_ms,
    p99_ms: update.p99_ms,
  };
  const index = points.findLastIndex((point) => Date.parse(point.ts) === minute);
  if (index >= 0) {
    return points.map((point, at) => (at === index ? { ...point, ...known } : point));
  }
  const last = points.at(-1);
  if (last && Date.parse(last.ts) > minute) return points;
  const added: MetricPoint = {
    ts: update.minute,
    covered: true,
    count_2xx: update.request_count - update.error_count - update.count_4xx,
    count_3xx: 0,
    auth_failure_count: 0,
    ...known,
  };
  return [...points, added];
}

function replaceInLists<T extends { id: string }>(client: QueryClient, key: string, item: T) {
  client.setQueriesData<{ items: T[] }>(
    { queryKey: [key, 'list'] },
    (page) =>
      page && {
        ...page,
        items: page.items.map((current) => (current.id === item.id ? item : current)),
      },
  );
}

function applyDetection(client: QueryClient, serviceId: string, message: StreamDetection) {
  const detection: Detection = message.detection;
  replaceInLists(client, 'detections', detection);
  void client.invalidateQueries({ queryKey: keys.detection(detection.id) });
  if (detection.incident_id) {
    void client.invalidateQueries({ queryKey: keys.incident(detection.incident_id) });
  }
  if (message.action === 'updated') return;
  void client.invalidateQueries({ queryKey: [...keys.detections, 'list'] });
  void client.invalidateQueries({ queryKey: keys.serviceDetail(serviceId) });
  void client.invalidateQueries({ queryKey: keys.services });
  if (message.action === 'created') {
    showToast({
      title: detection.title,
      detail: detection.service_name,
      severity: detection.severity,
      href: `/detections?detection=${detection.id}`,
    });
  }
}

function applyIncident(client: QueryClient, serviceId: string, message: StreamIncident) {
  const incident: Incident = message.incident;
  replaceInLists(client, 'incidents', incident);
  void client.invalidateQueries({ queryKey: keys.incident(incident.id) });
  if (message.action === 'updated') return;
  void client.invalidateQueries({ queryKey: [...keys.incidents, 'list'] });
  void client.invalidateQueries({ queryKey: keys.serviceDetail(serviceId) });
  void client.invalidateQueries({ queryKey: keys.health(serviceId) });
  void client.invalidateQueries({ queryKey: keys.services });
}

function applyStatus(client: QueryClient, serviceId: string, status: StreamStatus) {
  client.setQueryData<Service>(
    keys.serviceDetail(serviceId),
    (service) =>
      service && {
        ...service,
        learning: status.learning,
        health: { ...service.health, state: status.state },
      },
  );
  void client.invalidateQueries({ queryKey: keys.health(serviceId) });
  void client.invalidateQueries({ queryKey: keys.services });
}
