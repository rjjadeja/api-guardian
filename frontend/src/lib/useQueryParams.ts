import { useSearchParams } from 'react-router';

/** Filters live in the address, so a view can be reloaded and shared. */
export function useQueryParams() {
  const [params, setParams] = useSearchParams();

  const update = (changes: Record<string, string | null>, options?: { keepPage?: boolean }) => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (!options?.keepPage) next.delete('page');
        for (const [name, value] of Object.entries(changes)) {
          if (value) next.set(name, value);
          else next.delete(name);
        }
        return next;
      },
      { replace: true },
    );
  };

  return {
    text: (name: string) => params.get(name) ?? '',
    oneOf: <T extends string>(name: string, allowed: readonly T[]): T | undefined =>
      allowed.find((value) => value === params.get(name)),
    positive: (name: string): number | undefined => {
      const value = Number(params.get(name));
      return Number.isInteger(value) && value > 0 ? value : undefined;
    },
    update,
  };
}
