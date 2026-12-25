import type { PageInfo } from '../api/types';
import { Button } from './Button';

export function Pagination({ info, onPage }: { info: PageInfo; onPage: (page: number) => void }) {
  const pages = Math.max(1, Math.ceil(info.total / info.page_size));
  if (pages === 1) return null;
  const first = (info.page - 1) * info.page_size + 1;
  const last = Math.min(info.total, info.page * info.page_size);
  return (
    <nav className="pagination" aria-label="Pages">
      <span className="num">
        {first} to {last} of {info.total}
      </span>
      <span className="row">
        <Button
          small
          disabled={info.page <= 1}
          onClick={() => {
            onPage(info.page - 1);
          }}
        >
          Previous
        </Button>
        <Button
          small
          disabled={info.page >= pages}
          onClick={() => {
            onPage(info.page + 1);
          }}
        >
          Next
        </Button>
      </span>
    </nav>
  );
}
