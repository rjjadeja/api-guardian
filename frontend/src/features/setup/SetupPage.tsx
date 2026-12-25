import { Check, KeyRound, LoaderCircle } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { useCreateIngestKey, useIngestKeys, useRevokeIngestKey } from '../../api/queries';
import { API_URL } from '../../api/session';
import type { IngestKey, IngestKeyCreated, Service } from '../../api/types';
import { formatAgo } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { Button } from '../../ui/Button';
import { CodeBlock } from '../../ui/CodeBlock';
import { Dialog } from '../../ui/Dialog';
import { Segmented, TextField } from '../../ui/Field';
import { Moment } from '../../ui/Marks';
import { Pagination } from '../../ui/Pagination';
import { Panel } from '../../ui/Panel';
import { EmptyState, ErrorNotice, QueryView } from '../../ui/States';
import { useCan } from '../auth/useSession';
import { useCurrentService } from '../services/ServiceLayout';
import { environment, FRAMEWORKS, snippets } from './snippets';

export function SetupPage() {
  const service = useCurrentService();
  const params = useQueryParams();
  const mayManage = useCan('administer');
  const [created, setCreated] = useState<IngestKeyCreated | null>(null);
  const framework =
    params.oneOf(
      'framework',
      FRAMEWORKS.map((item) => item.value),
    ) ?? 'fastapi';
  const snippet = snippets[framework];

  return (
    <div className="setup-grid">
      <Panel
        title={`Connect ${service.name}`}
        aside={
          <Segmented
            label="Framework"
            value={framework}
            options={[...FRAMEWORKS]}
            onChange={(value) => {
              params.update({ framework: value });
            }}
          />
        }
      >
        <ol className="steps">
          <li>
            <h3>Install the SDK</h3>
            <p className="muted small">
              Installed from GitHub. The SDK has no dependencies of its own.
            </p>
            <CodeBlock label="Install command" code={snippet.install} />
          </li>
          <li>
            <h3>Set two variables</h3>
            <p className="muted small">
              {created
                ? 'This key is complete. It disappears when you leave this page.'
                : 'Create an ingestion key and use it here. Keys are shown only once.'}
            </p>
            <CodeBlock
              label="Environment variables"
              code={environment(API_URL, created?.key ?? `agk_${service.public_ref}_…`)}
            />
          </li>
          <li>
            <h3>
              Add the middleware in <code>{snippet.file}</code>
            </h3>
            <p className="muted small">
              <code>{snippet.hook}</code> tells clients apart. Its value is hashed before it leaves
              your application.
            </p>
            <CodeBlock label="Middleware code" code={snippet.code} />
          </li>
          <li>
            <h3>Send a request to your API</h3>
            <FirstEvent service={service} />
          </li>
        </ol>
      </Panel>
      <div className="stack">
        <KeysPanel service={service} mayManage={mayManage} onCreated={setCreated} />
        <Panel title="What is sent">
          <p>
            Time, method, route template, status, latency, response size, hashed identifiers, IP
            address, and whether credentials were present and accepted.
          </p>
          <p className="muted">
            Never bodies, header values, query strings, tokens or real identifiers. Set{' '}
            <code>API_GUARDIAN_ENABLED=false</code> to switch the SDK off.
          </p>
        </Panel>
      </div>
    </div>
  );
}

function FirstEvent({ service }: { service: Service }) {
  if (service.first_event_at) {
    return (
      <p className="first-event first-event--done" role="status">
        <Check size={16} aria-hidden />
        <span>
          First event received <Moment at={service.first_event_at} />.{' '}
          <Link to={`/services/${service.id}`}>See the health of this service</Link>
        </span>
      </p>
    );
  }
  return (
    <p className="first-event" role="status">
      <LoaderCircle size={16} className="spin" aria-hidden />
      Waiting for the first event
    </p>
  );
}

interface KeysProps {
  service: Service;
  mayManage: boolean;
  onCreated: (key: IngestKeyCreated) => void;
}

function KeysPanel({ service, mayManage, onCreated }: KeysProps) {
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<IngestKey | null>(null);
  const ingestKeys = useIngestKeys(service.id, page);
  return (
    <Panel
      title="Ingestion keys"
      aside={
        mayManage && (
          <Button
            small
            onClick={() => {
              setCreating(true);
            }}
          >
            Create key
          </Button>
        )
      }
      flush
    >
      <QueryView query={ingestKeys}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState icon={KeyRound} title="No key yet">
              {mayManage
                ? 'The SDK needs a key to send data.'
                : 'An administrator of this workspace can create one.'}
            </EmptyState>
          ) : (
            <>
              <ul className="key-list">
                {data.items.map((item) => (
                  <li key={item.id} className={item.revoked_at ? 'key-list--revoked' : undefined}>
                    <div>
                      <strong>{item.name}</strong>
                      <p className="mono small truncate">{item.display_prefix}…</p>
                      <p className="muted small">
                        {item.revoked_at ? (
                          <>
                            Revoked <Moment at={item.revoked_at} />
                          </>
                        ) : item.last_used_at ? (
                          `Last used ${formatAgo(item.last_used_at)}`
                        ) : (
                          'Never used'
                        )}
                      </p>
                    </div>
                    {mayManage && !item.revoked_at && (
                      <Button
                        small
                        variant="danger"
                        aria-label={`Revoke ${item.name}`}
                        onClick={() => {
                          setRevoking(item);
                        }}
                      >
                        Revoke
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
              <Pagination info={data} onPage={setPage} />
            </>
          )
        }
      </QueryView>
      {creating && (
        <CreateKeyDialog
          serviceId={service.id}
          onCreated={onCreated}
          onClose={() => {
            setCreating(false);
          }}
        />
      )}
      {revoking && (
        <RevokeDialog
          serviceId={service.id}
          ingestKey={revoking}
          onClose={() => {
            setRevoking(null);
          }}
        />
      )}
    </Panel>
  );
}

interface CreateProps {
  serviceId: string;
  onCreated: (key: IngestKeyCreated) => void;
  onClose: () => void;
}

function CreateKeyDialog({ serviceId, onCreated, onClose }: CreateProps) {
  const create = useCreateIngestKey(serviceId);
  if (create.data) {
    return (
      <Dialog title="Copy the key now" onClose={onClose}>
        <div className="form">
          <p>It is shown only once. Only a hash of it is stored.</p>
          <CodeBlock label="Ingestion key" code={create.data.key} />
          <div className="dialog__foot">
            <Button variant="primary" onClick={onClose}>
              I have copied it
            </Button>
          </div>
        </div>
      </Dialog>
    );
  }
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get('name')).trim();
    create.mutate(name, { onSuccess: onCreated });
  };
  return (
    <Dialog title="Create an ingestion key" onClose={onClose}>
      <form className="form" onSubmit={submit}>
        {create.error && <ErrorNotice error={create.error} />}
        <TextField
          label="Name"
          name="name"
          required
          maxLength={60}
          hint="For example where the key is used: production cluster"
        />
        <div className="dialog__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={create.isPending}>
            Create key
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

interface RevokeProps {
  serviceId: string;
  ingestKey: IngestKey;
  onClose: () => void;
}

function RevokeDialog({ serviceId, ingestKey, onClose }: RevokeProps) {
  const revoke = useRevokeIngestKey(serviceId);
  return (
    <Dialog title={`Revoke ${ingestKey.name}?`} onClose={onClose}>
      <div className="form">
        {revoke.error && <ErrorNotice error={revoke.error} />}
        <p>
          Applications with this key stop reporting within 30 seconds. This cannot be undone. To
          replace a key without a gap, create the new one first.
        </p>
        <div className="dialog__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="danger"
            busy={revoke.isPending}
            onClick={() => {
              revoke.mutate(ingestKey.id, { onSuccess: onClose });
            }}
          >
            Revoke key
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
