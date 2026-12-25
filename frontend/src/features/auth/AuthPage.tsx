import { useMutation } from '@tanstack/react-query';
import type { FormEvent } from 'react';
import { Link, Navigate, useLocation } from 'react-router';
import { api, unwrap } from '../../api/client';
import { ApiError } from '../../api/problem';
import { session } from '../../api/session';
import type { AuthSession } from '../../api/types';
import { Button } from '../../ui/Button';
import { TextField } from '../../ui/Field';
import { ErrorNotice, Notice } from '../../ui/States';
import { Info } from 'lucide-react';
import { Brand } from '../layout/Brand';
import { AuthPreview } from './AuthPreview';
import { useSession } from './useSession';

const DEMO = {
  email: import.meta.env.VITE_DEMO_EMAIL ?? '',
  password: import.meta.env.VITE_DEMO_PASSWORD ?? '',
};

const start = (auth: AuthSession) => {
  session.start(auth);
};

export function AuthPage({ mode }: { mode: 'login' | 'signup' }) {
  const state = useSession();
  const location = useLocation();
  const login = useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      unwrap(api.POST('/auth/login', { body })),
    onSuccess: start,
  });
  const signup = useMutation({
    mutationFn: (body: {
      email: string;
      password: string;
      display_name: string;
      tenant_name: string;
    }) => unwrap(api.POST('/auth/signup', { body })),
    onSuccess: start,
  });

  if (state.status === 'signed-in') {
    const target = (location.state as { from?: string } | null)?.from ?? '/services';
    return <Navigate to={target} replace />;
  }

  const isSignup = mode === 'signup';
  const active = isSignup ? signup : login;
  const error = active.error;
  const fields = error instanceof ApiError ? error.fields : {};
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const value = (name: string) => {
      const entry = form.get(name);
      return typeof entry === 'string' ? entry : '';
    };
    const credentials = { email: value('email').trim(), password: value('password') };
    if (isSignup) {
      signup.mutate({
        ...credentials,
        display_name: value('display_name').trim(),
        tenant_name: value('tenant_name').trim(),
      });
    } else {
      login.mutate(credentials);
    }
  };

  return (
    <main className="auth">
      <div className="auth__form">
        <Brand />
        <div className="stack-s">
          <h1>{isSignup ? 'Create a workspace' : 'Sign in'}</h1>
          {isSignup && (
            <p className="muted">You become its administrator and can add colleagues later.</p>
          )}
        </div>
        {state.status === 'signed-out' && state.expired && !error && (
          <Notice icon={Info}>Your session has ended. Please sign in again.</Notice>
        )}
        {error && Object.keys(fields).length === 0 && <ErrorNotice error={error} />}
        <form className="form" onSubmit={submit} key={mode}>
          {isSignup && (
            <>
              <TextField
                label="Workspace name"
                name="tenant_name"
                required
                maxLength={100}
                autoComplete="organization"
                error={fields.tenant_name}
              />
              <TextField
                label="Your name"
                name="display_name"
                required
                maxLength={100}
                autoComplete="name"
                error={fields.display_name}
              />
            </>
          )}
          <TextField
            label="Email"
            name="email"
            type="email"
            required
            maxLength={254}
            autoComplete="email"
            error={fields.email}
          />
          <TextField
            label="Password"
            name="password"
            type="password"
            required
            minLength={isSignup ? 10 : 1}
            maxLength={128}
            autoComplete={isSignup ? 'new-password' : 'current-password'}
            hint={isSignup ? 'At least 10 characters' : undefined}
            error={fields.password}
          />
          <Button type="submit" variant="primary" busy={active.isPending}>
            {isSignup ? 'Create workspace' : 'Sign in'}
          </Button>
        </form>
        <p className="muted">
          {isSignup ? 'Already have an account? ' : 'New here? '}
          <Link to={isSignup ? '/login' : '/signup'}>
            {isSignup ? 'Sign in' : 'Create a workspace'}
          </Link>
        </p>
        {DEMO.email && DEMO.password && (
          <div className="auth__demo">
            <div>
              <strong>Look around first</strong>
              <p className="muted small">
                A shared workspace with simulated traffic. Its data is reset every day.
              </p>
            </div>
            <Button
              busy={login.isPending}
              onClick={() => {
                login.mutate(DEMO);
              }}
            >
              Open the demo
            </Button>
          </div>
        )}
      </div>
      <AuthPreview />
    </main>
  );
}
