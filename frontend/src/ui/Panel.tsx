import type { ReactNode } from 'react';

interface Props {
  title?: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
  /** Without padding, for tables that reach the border. */
  flush?: boolean;
}

export function Panel({ title, aside, children, flush = false }: Props) {
  return (
    <section className="panel">
      {title && (
        <div className="panel__head">
          <h2>{title}</h2>
          {aside}
        </div>
      )}
      {flush ? children : <div className="panel__body">{children}</div>}
    </section>
  );
}
