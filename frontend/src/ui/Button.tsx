import type { ButtonHTMLAttributes } from 'react';

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'default' | 'primary' | 'danger' | 'quiet';
  small?: boolean;
  /** Blocks the button and announces that work is in progress. */
  busy?: boolean;
}

export function Button({
  variant = 'default',
  small = false,
  busy = false,
  className = '',
  disabled,
  type = 'button',
  ...rest
}: Props) {
  const classes = ['button', `button--${variant}`, small && 'button--small', className];
  return (
    <button
      type={type}
      className={classes.filter(Boolean).join(' ')}
      disabled={disabled ?? busy}
      aria-busy={busy || undefined}
      {...rest}
    />
  );
}
