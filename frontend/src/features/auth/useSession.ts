import { useSyncExternalStore } from 'react';
import { session } from '../../api/session';
import { can, type Permission } from '../../lib/permissions';

export const useSession = () => useSyncExternalStore(session.subscribe, session.get);

/** The signed in user. Only for screens behind the sign in. */
export function useIdentity() {
  const state = useSession();
  if (state.status !== 'signed-in') throw new Error('This screen needs a signed in user');
  return { user: state.user, tenant: state.tenant };
}

export const useCan = (permission: Permission) => can(useIdentity().user.role, permission);
