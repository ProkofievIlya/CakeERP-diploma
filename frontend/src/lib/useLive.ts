import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { accessToken } from '../api/client';
import { useToast } from '../components/toast';
import { LiveClient, type LiveEvent } from './live';

/** One connection per browser tab, shared by every page. */
export const live = new LiveClient(accessToken);

/** Subscribes a component to live events; the latest handler is used without re-subscribing. */
export function useLiveEvent(handler: (e: LiveEvent) => void): void {
  const ref = useRef(handler);
  useEffect(() => {
    ref.current = handler;
  });
  useEffect(() => live.on((e) => ref.current(e)), []);
}

/** True while the live connection is open (the "live" badge). */
export function useLiveConnected(): boolean {
  return useSyncExternalStore(
    (cb) => live.onStatus(cb),
    () => live.connected,
    () => false,
  );
}

/**
 * Opens the connection for the signed-in user (rendered once inside the Shell) and handles events every
 * page needs: a new notification refreshes the bell and the counters and shows a toast.
 */
export function useLiveConnection(): void {
  const qc = useQueryClient();
  const toast = useToast();
  useEffect(() => {
    live.start();
    return () => live.stop();
  }, []);
  useLiveEvent((e) => {
    if (e.type !== 'notification') return;
    void qc.invalidateQueries({ queryKey: ['notifications'] });
    toast(e.title, e.level === 'INFO' ? 'info' : 'error');
  });
}
