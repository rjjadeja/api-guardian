import { CircleAlert, ServerCog } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { API_URL } from '../../api/session';
import { Button } from '../../ui/Button';
import { Brand } from '../layout/Brand';

type Phase = 'checking' | 'waking' | 'ready' | 'failed';

const PATIENCE_MS = 3000;
const RETRY_MS = 5000;
/** One check may take this long, because the host holds a request while the server starts. */
const CHECK_MS = 60_000;
/** Most starts take about a minute. Now and then the host needs several tries. */
const GIVE_UP_MS = 300_000;
const USUAL_SECONDS = 90;

async function isAwake(signal: AbortSignal): Promise<boolean> {
  try {
    const response = await fetch(`${API_URL}/health`, { signal });
    return response.ok;
  } catch {
    return false;
  }
}

/** Free hosting stops the server when nobody uses it. The first visit has to wait for it. */
export function ServerGate({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>('checking');
  const [round, setRound] = useState(0);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const started = Date.now();
    let retry: ReturnType<typeof setTimeout> | undefined;

    const check = async () => {
      const awake = await isAwake(
        AbortSignal.any([controller.signal, AbortSignal.timeout(CHECK_MS)]),
      );
      if (controller.signal.aborted) return;
      if (awake) {
        setPhase('ready');
        controller.abort();
        clearInterval(clock);
      } else if (Date.now() - started >= GIVE_UP_MS) {
        setPhase('failed');
        clearInterval(clock);
      } else {
        retry = setTimeout(() => void check(), RETRY_MS);
      }
    };
    const clock = setInterval(() => {
      const elapsed = Date.now() - started;
      setSeconds(Math.floor(elapsed / 1000));
      if (elapsed >= PATIENCE_MS) setPhase((now) => (now === 'checking' ? 'waking' : now));
    }, 1000);
    void check();
    return () => {
      controller.abort();
      clearInterval(clock);
      clearTimeout(retry);
    };
  }, [round]);

  if (phase === 'ready') return children;
  return (
    <main className="gate">
      <Brand />
      {phase === 'waking' && (
        <div className="gate__box" role="status">
          <ServerCog size={26} strokeWidth={1.5} aria-hidden />
          <h1>Waking the server</h1>
          <p className="muted">
            {seconds < USUAL_SECONDS
              ? 'The server sleeps when nobody is using it. Starting takes about a minute, and this page continues on its own.'
              : 'It takes longer than usual today. Please leave this page open, it continues on its own.'}
          </p>
          <div className="gate__bar">
            <span style={{ width: `${Math.min(95, (seconds / USUAL_SECONDS) * 100)}%` }} />
          </div>
          <p className="muted small num" aria-hidden>
            {seconds} s
          </p>
        </div>
      )}
      {phase === 'failed' && (
        <div className="gate__box" role="alert">
          <CircleAlert size={26} strokeWidth={1.5} aria-hidden />
          <h1>The server did not start</h1>
          <p className="muted">It has not answered for five minutes. Please try again later.</p>
          <Button
            variant="primary"
            onClick={() => {
              setPhase('checking');
              setSeconds(0);
              setRound((value) => value + 1);
            }}
          >
            Try again
          </Button>
        </div>
      )}
    </main>
  );
}
