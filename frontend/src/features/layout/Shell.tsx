import { useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  FlaskConical,
  LogOut,
  Menu,
  Moon,
  Radar,
  Settings,
  Siren,
  Sun,
  type LucideIcon,
} from 'lucide-react';
import { useState } from 'react';
import { Navigate, NavLink, Outlet, useLocation } from 'react-router';
import { api } from '../../api/client';
import { useIncidents } from '../../api/queries';
import { session } from '../../api/session';
import { roleLabel } from '../../lib/labels';
import { Button } from '../../ui/Button';
import { Toasts } from '../../ui/Toasts';
import { useIdentity, useSession } from '../auth/useSession';
import { Brand } from './Brand';
import { useTheme } from './theme';

export function Shell() {
  const state = useSession();
  const location = useLocation();
  if (state.status === 'restoring') return null;
  if (state.status === 'signed-out') {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  return <SignedIn />;
}

function SignedIn() {
  const { user, tenant } = useIdentity();
  const { theme, toggle } = useTheme();
  const [open, setOpen] = useState(false);
  const client = useQueryClient();
  const active = useIncidents({ page: 1, state: 'ACTIVE' }).data?.total ?? 0;

  const signOut = async () => {
    const token = session.refreshToken();
    if (token) {
      // The token is forgotten here even when the server cannot be reached.
      await api.POST('/auth/logout', { body: { refresh_token: token } }).catch(() => undefined);
    }
    session.end();
    client.clear();
  };
  const close = () => {
    setOpen(false);
  };

  return (
    <div className="shell">
      <a className="skip-link" href="#content">
        Skip to content
      </a>
      <header className={open ? 'rail rail--open' : 'rail'}>
        <div className="rail__top">
          <Brand />
          {tenant.is_demo && <span className="demo-mark">Demo data</span>}
          <button
            type="button"
            className="rail__menu"
            aria-expanded={open}
            aria-controls="navigation"
            onClick={() => {
              setOpen(!open);
            }}
          >
            <Menu size={20} aria-hidden />
            <span className="sr-only">Menu</span>
          </button>
        </div>
        <div className="rail__body" id="navigation">
          <div className="rail__tenant">
            <span className="truncate">{tenant.name}</span>
            {tenant.is_demo && <span className="demo-mark">Demo data</span>}
          </div>
          <nav aria-label="Main" onClickCapture={close}>
            <RailLink to="/services" icon={Activity} label="Services" />
            <RailLink to="/detections" icon={Radar} label="Detections" />
            <RailLink to="/incidents" icon={Siren} label="Incidents" count={active} />
            {tenant.is_demo && <RailLink to="/simulator" icon={FlaskConical} label="Simulator" />}
            <RailLink to="/settings" icon={Settings} label="Workspace" />
          </nav>
          <div className="rail__user">
            <div>
              <p className="truncate">{user.display_name}</p>
              <p className="rail__role">{roleLabel[user.role]}</p>
            </div>
            <Button
              variant="quiet"
              small
              aria-label={theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'}
              onClick={toggle}
            >
              {theme === 'dark' ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
            </Button>
            <Button variant="quiet" small aria-label="Sign out" onClick={() => void signOut()}>
              <LogOut size={16} aria-hidden />
            </Button>
          </div>
        </div>
      </header>
      <main id="content" tabIndex={-1}>
        <Outlet />
      </main>
      <Toasts />
    </div>
  );
}

interface RailLinkProps {
  to: string;
  icon: LucideIcon;
  label: string;
  count?: number;
}

function RailLink({ to, icon: Icon, label, count = 0 }: RailLinkProps) {
  return (
    <NavLink to={to} className="rail__link">
      <Icon size={17} strokeWidth={1.8} aria-hidden />
      {label}
      {count > 0 && (
        <span className="rail__count">
          {count}
          <span className="sr-only"> active</span>
        </span>
      )}
    </NavLink>
  );
}
