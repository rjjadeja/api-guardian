import type { IncomingMessage, ServerResponse } from 'node:http';

export interface GuardianOptions<Req = any> {
  /** Ingestion key. Default: API_GUARDIAN_KEY. Without a key nothing is captured. */
  key?: string;
  /** Address of the platform. Default: API_GUARDIAN_URL, then http://localhost:8083. */
  url?: string;
  /** Default true. The variable API_GUARDIAN_ENABLED wins over this option. */
  enabled?: boolean;
  /** Private salt for pseudonyms. Default: API_GUARDIAN_HASH_SALT, then derived from the key. */
  hashSalt?: string;
  /** Hash the client id. Default true. */
  hashClientId?: boolean;
  /** Keep only /24 of an IPv4 and /48 of an IPv6 address. Default false. */
  truncateIp?: boolean;
  /** Take the last address of X-Forwarded-For. Default false. */
  trustProxy?: boolean;
  /** Stable identifier of the caller. */
  clientId?: (req: Req) => string | number | null | undefined;
  /** Owner of the resource that was accessed. Always hashed. */
  ownerId?: (req: Req) => string | number | null | undefined;
  /** Whether the request was authenticated. Default: derived from credentials and status. */
  authenticated?: (req: Req) => boolean | null | undefined;
  /** Names of cookies that count as credentials. Only their presence is checked. */
  credentialCookies?: string[];
  /** Route templates that are not captured, for example '/health'. */
  excludeRoutes?: string[];
  /** Default 10000 events. The oldest are dropped first. */
  queueSize?: number;
  /** Default 200 events, at most 500. */
  batchSize?: number;
  /** Default 5000. */
  flushIntervalMs?: number;
  /** Limit for one whole request to the platform. Default 3000. */
  timeoutMs?: number;
}

export interface GuardianStats {
  captured: number;
  sent: number;
  dropped: number;
  queued: number;
}

export interface GuardianMiddleware {
  (req: IncomingMessage, res: ServerResponse, next: (error?: unknown) => void): void;
  stats(): GuardianStats;
  /** Send waiting events, for at most `limitMs` (default 2000), and stop capturing. */
  shutdown(limitMs?: number): Promise<void>;
}

export function guardian<Req = any>(options?: GuardianOptions<Req>): GuardianMiddleware;
