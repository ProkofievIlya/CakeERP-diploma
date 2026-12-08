import { useEffect, useState } from 'react';

/** Search with debounce + page; resets the page when the filters change. */
export function useListState(delay = 300) {
  const [search, setSearch] = useState('');
  const [debounced, setDebounced] = useState('');
  const [page, setPage] = useState(1);
  useEffect(() => {
    const t = setTimeout(() => {
      setDebounced(search);
      setPage(1);
    }, delay);
    return () => clearTimeout(t);
  }, [search, delay]);
  return { search, setSearch, debounced, page, setPage };
}
