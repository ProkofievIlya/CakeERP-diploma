import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError, del, patch, post, qs, upload } from './client';
import type { Cost, Counters, Dictionaries, Ingredient, Me, Need, Page, Recipe } from './types';

type ListParams = Record<string, string | number | undefined>;

/**
 * The signed-in user. A 401/403 means "not signed in" at once; a deploy or a 5xx is retried, so a short
 * outage does not show the sign-in page.
 */
export const useMe = () =>
  useQuery({
    queryKey: ['me'],
    queryFn: () => api<Me>('/me/'),
    retry: (n, e) => n < 4 && !(e instanceof ApiError && (e.status === 401 || e.status === 403)),
    retryDelay: (n) => Math.min(1000 * 2 ** n, 8000),
  });

/** Saves the own profile; the answer replaces the cached user, so the header updates at once. */
export function useUpdateMe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: Partial<Me>) => patch<Me>('/me/', data),
    onSuccess: (me) => qc.setQueryData(['me'], me),
  });
}

/** Own avatar (blob = upload, null = remove) or, with userId, another user's (administrator). */
export function useAvatar(userId?: number) {
  const qc = useQueryClient();
  const base = userId ? `/users/${userId}/avatar/` : '/me/avatar/';
  return useMutation({
    mutationFn: (blob: Blob | null) => {
      if (!blob) return api<Me>(base, { method: 'DELETE' });
      const form = new FormData();
      form.append('file', blob, 'avatar.jpg');
      return upload<Me>(base, form);
    },
    onSuccess: (data) => {
      if (!userId) qc.setQueryData(['me'], data);
      void qc.invalidateQueries({ queryKey: ['users'] });
      if (userId) void qc.invalidateQueries({ queryKey: ['me'] });
    },
  });
}

export const useDictionaries = () =>
  useQuery({ queryKey: ['dictionaries'], queryFn: () => api<Dictionaries>('/dictionaries/'), staleTime: Infinity });

export const useHealth = () =>
  useQuery({ queryKey: ['health'], queryFn: () => api<Record<string, string>>('/health/'), refetchInterval: 30_000 });

function useList<T>(resource: string, params: ListParams) {
  return useQuery({
    queryKey: [resource, params],
    queryFn: () => api<Page<T>>(`/${resource}/${qs(params)}`),
    placeholderData: keepPreviousData,
  });
}

export const useIngredients = (p: ListParams) => useList<Ingredient>('ingredients', p);
export const useRecipes = (p: ListParams) => useList<Recipe>('recipes', p);

export const useRecipeCost = (id: string) =>
  useQuery({ queryKey: ['recipes', id, 'cost'], queryFn: () => api<Cost>(`/recipes/${id}/cost/`) });

export const useRequirements = (id: string, batches: string) =>
  useQuery({
    queryKey: ['recipes', id, 'requirements', batches],
    queryFn: () => api<Need[]>(`/recipes/${id}/requirements/${qs({ batches })}`),
    enabled: Number(batches.replace(',', '.')) > 0,
  });

/** create (id = null) or update; invalidates the resource list on success */
export function useSave<T extends { id?: number }>(resource: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, data }: { id: number | null; data: Partial<T> }) =>
      id ? patch<T>(`/${resource}/${id}/`, data) : post<T>(`/${resource}/`, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: [resource] }),
  });
}

export function useDelete(resource: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => del(`/${resource}/${id}/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: [resource] }),
  });
}

/** Header and Overview counters in one request (the backend view is async). */
export const useCounters = () =>
  useQuery({
    queryKey: ['notifications', 'counters'],
    queryFn: () => api<Counters>('/counters/'),
    refetchInterval: 60_000,
  });

export const useUnreadCount = () => {
  const counters = useCounters();
  return { ...counters, data: counters.data?.unread };
};
