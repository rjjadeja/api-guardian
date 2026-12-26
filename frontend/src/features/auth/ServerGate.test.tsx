import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ServerGate } from './ServerGate';

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const open = () => render(<ServerGate>dashboard</ServerGate>);

it('goes straight on when the server answers', async () => {
  fetchMock.mockResolvedValue(new Response('{}'));
  open();
  await pass(0);
  expect(screen.getByText('dashboard')).toBeInTheDocument();
});

it('explains the wait on a cold start and continues on its own', async () => {
  fetchMock.mockRejectedValue(new TypeError('failed'));
  open();
  await pass(1000);
  expect(screen.queryByText('Waking the server')).toBeNull();
  await pass(3000);
  expect(screen.getByRole('status')).toHaveTextContent('Waking the server');
  fetchMock.mockResolvedValue(new Response('{}'));
  await pass(6000);
  expect(screen.getByText('dashboard')).toBeInTheDocument();
});

it('stops after five minutes and offers another try', async () => {
  fetchMock.mockResolvedValue(new Response(null, { status: 503 }));
  open();
  await pass(200_000);
  expect(screen.getByRole('status')).toHaveTextContent('longer than usual');
  await pass(110_000);
  expect(screen.getByRole('alert')).toHaveTextContent('The server did not start');
  fetchMock.mockResolvedValue(new Response('{}'));
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await pass(0);
  expect(screen.getByText('dashboard')).toBeInTheDocument();
});
