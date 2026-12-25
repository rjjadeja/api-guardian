import { Check, Copy } from 'lucide-react';
import { useState } from 'react';
import { Button } from './Button';

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [result, setResult] = useState<'idle' | 'copied' | 'failed'>('idle');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setResult('copied');
    } catch {
      setResult('failed');
    }
    setTimeout(() => {
      setResult('idle');
    }, 2000);
  };
  const Icon = result === 'copied' ? Check : Copy;
  return (
    <Button small onClick={() => void copy()}>
      <Icon size={13} aria-hidden />
      <span aria-live="polite">
        {result === 'idle' ? label : result === 'copied' ? 'Copied' : 'Select and copy'}
      </span>
    </Button>
  );
}

export function CodeBlock({ code, label }: { code: string; label: string }) {
  return (
    <div className="code">
      {/* Long lines scroll, so the block has to be reachable by keyboard. */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
      <pre tabIndex={0} aria-label={label}>
        {code}
      </pre>
      <CopyButton text={code} />
    </div>
  );
}
