import { useState, type FormEvent } from 'react';
import { ApiError } from '../../api/problem';
import {
  useCreateUser,
  useDeleteUser,
  useUpdateTenant,
  useUpdateUser,
  useUsers,
} from '../../api/queries';
import type { Role, User } from '../../api/types';
import { roleDescription, roleLabel, ROLES } from '../../lib/labels';
import { Button } from '../../ui/Button';
import { Dialog } from '../../ui/Dialog';
import { FilterSelect, SelectField, TextField } from '../../ui/Field';
import { Moment } from '../../ui/Marks';
import { Pagination } from '../../ui/Pagination';
import { Panel } from '../../ui/Panel';
import { ErrorNotice, PermissionState, QueryView } from '../../ui/States';
import { useCan, useIdentity } from '../auth/useSession';
import { PageHeader } from '../layout/PageHeader';

export function WorkspacePage() {
  const { tenant, user } = useIdentity();
  const mayAdminister = useCan('administer');
  return (
    <div className="page">
      <PageHeader
        title="Workspace"
        description={`You are signed in as ${user.email} with the role ${roleLabel[user.role]}`}
      />
      {mayAdminister ? (
        <>
          <TenantPanel name={tenant.name} />
          <UsersPanel currentUserId={user.id} />
        </>
      ) : (
        <section className="panel">
          <PermissionState>
            Only admins can manage {tenant.name} and its users. Your role allows:{' '}
            {roleDescription[user.role].toLowerCase()}.
          </PermissionState>
        </section>
      )}
    </div>
  );
}

function TenantPanel({ name }: { name: string }) {
  const update = useUpdateTenant();
  return (
    <Panel title="Name">
      <form
        className="inline-form"
        onSubmit={(event) => {
          event.preventDefault();
          update.mutate(String(new FormData(event.currentTarget).get('name')).trim());
        }}
      >
        <TextField
          label="Workspace name"
          name="name"
          required
          maxLength={100}
          defaultValue={name}
        />
        <Button type="submit" busy={update.isPending}>
          Save
        </Button>
      </form>
      {update.error && <ErrorNotice error={update.error} />}
      <p className="muted small" role="status">
        {update.isSuccess && 'Saved'}
      </p>
    </Panel>
  );
}

function UsersPanel({ currentUserId }: { currentUserId: string }) {
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<User | null>(null);
  const users = useUsers(page);
  const update = useUpdateUser();
  return (
    <Panel
      title="Users"
      aside={
        <Button
          small
          onClick={() => {
            setCreating(true);
          }}
        >
          Add user
        </Button>
      }
      flush
    >
      {update.error && (
        <div className="panel__body">
          <ErrorNotice error={update.error} />
        </div>
      )}
      <QueryView query={users}>
        {(data) => (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Role</th>
                    <th>Last sign in</th>
                    <th>State</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((user) => (
                    <tr key={user.id}>
                      <td>
                        <strong>{user.display_name}</strong>
                        {user.id === currentUserId && <span className="muted"> (you)</span>}
                        <p className="muted small">{user.email}</p>
                      </td>
                      <td>
                        <FilterSelect
                          label={`Role of ${user.display_name}`}
                          value={user.role}
                          disabled={update.isPending}
                          onChange={(event) => {
                            update.mutate({ id: user.id, role: event.target.value as Role });
                          }}
                        >
                          {ROLES.map((role) => (
                            <option key={role} value={role}>
                              {roleLabel[role]}
                            </option>
                          ))}
                        </FilterSelect>
                      </td>
                      <td>
                        {user.last_login_at ? (
                          <Moment at={user.last_login_at} />
                        ) : (
                          <span className="muted">Never</span>
                        )}
                      </td>
                      <td>
                        <span className={user.is_active ? 'tag tag--good' : 'tag'}>
                          {user.is_active ? 'Active' : 'Deactivated'}
                        </span>
                      </td>
                      <td>
                        <span className="row nowrap">
                          <Button
                            small
                            disabled={update.isPending}
                            aria-label={`${user.is_active ? 'Deactivate' : 'Activate'} ${user.display_name}`}
                            onClick={() => {
                              update.mutate({ id: user.id, is_active: !user.is_active });
                            }}
                          >
                            {user.is_active ? 'Deactivate' : 'Activate'}
                          </Button>
                          <Button
                            small
                            variant="danger"
                            aria-label={`Delete ${user.display_name}`}
                            onClick={() => {
                              setDeleting(user);
                            }}
                          >
                            Delete
                          </Button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination info={data} onPage={setPage} />
          </>
        )}
      </QueryView>
      {creating && (
        <CreateUserDialog
          onClose={() => {
            setCreating(false);
          }}
        />
      )}
      {deleting && (
        <DeleteUserDialog
          user={deleting}
          onClose={() => {
            setDeleting(null);
          }}
        />
      )}
    </Panel>
  );
}

function CreateUserDialog({ onClose }: { onClose: () => void }) {
  const create = useCreateUser();
  const [role, setRole] = useState<Role>('ANALYST');
  const fields = create.error instanceof ApiError ? create.error.fields : {};
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    create.mutate(
      {
        display_name: String(form.get('display_name')).trim(),
        email: String(form.get('email')).trim(),
        password: String(form.get('password')),
        role,
      },
      { onSuccess: onClose },
    );
  };
  return (
    <Dialog title="Add a user" onClose={onClose}>
      <form className="form" onSubmit={submit}>
        {create.error && Object.keys(fields).length === 0 && <ErrorNotice error={create.error} />}
        <TextField
          label="Name"
          name="display_name"
          required
          maxLength={100}
          error={fields.display_name}
        />
        <TextField
          label="Email"
          name="email"
          type="email"
          required
          maxLength={254}
          error={fields.email}
        />
        <SelectField
          label="Role"
          value={role}
          hint={roleDescription[role]}
          onChange={(event) => {
            setRole(event.target.value as Role);
          }}
        >
          {ROLES.map((value) => (
            <option key={value} value={value}>
              {roleLabel[value]}
            </option>
          ))}
        </SelectField>
        <TextField
          label="Initial password"
          name="password"
          type="password"
          required
          minLength={10}
          maxLength={128}
          autoComplete="new-password"
          hint="At least 10 characters. No email is sent, so pass it on yourself."
          error={fields.password}
        />
        <div className="dialog__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={create.isPending}>
            Add user
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function DeleteUserDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const remove = useDeleteUser();
  return (
    <Dialog title={`Delete ${user.display_name}?`} onClose={onClose}>
      <div className="form">
        {remove.error && <ErrorNotice error={remove.error} />}
        <p>The account is removed for good. To block it for a while, deactivate it instead.</p>
        <div className="dialog__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="danger"
            busy={remove.isPending}
            onClick={() => {
              remove.mutate(user.id, { onSuccess: onClose });
            }}
          >
            Delete user
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
