/**
 * Live events over a WebSocket (backend: apps/core/live.py, /ws/live/): new notifications and the progress of
 * an exchange with 1C arrive at once instead of at the next poll. The socket is only a hint: everything it
 * reports is also read through the ordinary API, so a lost connection just means slower updates.
 *
 * The access token goes as the second subprotocol (a browser cannot set Authorization on a WebSocket).
 * The connection is restored with a growing pause; code 4401 means the token expired: a fresh one is taken.
 */

export interface NotificationEvent {
  type: 'notification';
  id: number;
  level: 'INFO' | 'WARNING' | 'DANGER';
  title: string;
  link: string;
}

export interface ExchangeEvent {
  type: 'exchange';
  run: string;
  source: string;
  dry_run: boolean;
  stage: string;
  done?: number;
  total?: number;
  log_id?: number;
  status?: string;
}

export type LiveEvent = NotificationEvent | ExchangeEvent | { type: 'hello'; groups: string[] } | { type: 'pong' };
type Handler = (e: LiveEvent) => void;

export const PROTOCOL = 'cakeerp';
export const CLOSE_EXPIRED = 4401;
const PING_MS = 25_000; // proxies drop idle connections after about a minute
const MAX_PAUSE_MS = 30_000;

/** Where the socket connects: VITE_WS_URL when the API lives on another host, else this site. */
export function liveUrl(loc: Pick<Location, 'protocol' | 'host'> = location, configured = import.meta.env.VITE_WS_URL) {
  if (configured) return configured as string;
  return `${loc.protocol === 'https:' ? 'wss:' : 'ws:'}//${loc.host}/ws/live/`;
}

/** Pause before reconnect attempt n (1, 2, 4 … 30 s). */
export function pause(attempt: number): number {
  return Math.min(1000 * 2 ** Math.max(0, attempt - 1), MAX_PAUSE_MS);
}

export class LiveClient {
  private ws: WebSocket | null = null;
  private handlers = new Set<Handler>();
  private statusHandlers = new Set<(connected: boolean) => void>();
  private attempt = 0;
  private fresh = false;
  private stopped = true;
  private generation = 0; // a stop() makes a token request still in flight useless
  private timer: ReturnType<typeof setTimeout> | undefined;
  private ping: ReturnType<typeof setInterval> | undefined;
  connected = false;

  constructor(
    private token: (fresh: boolean) => Promise<string | null>,
    private url: () => string = () => liveUrl(),
    private Socket: typeof WebSocket = WebSocket,
  ) {}

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.generation += 1;
    void this.open();
  }

  stop(): void {
    this.stopped = true;
    this.generation += 1;
    clearTimeout(this.timer);
    clearInterval(this.ping);
    this.ws?.close(1000);
    this.ws = null;
    this.setConnected(false);
  }

  on(h: Handler): () => void {
    this.handlers.add(h);
    return () => this.handlers.delete(h);
  }

  onStatus(h: (connected: boolean) => void): () => void {
    this.statusHandlers.add(h);
    return () => this.statusHandlers.delete(h);
  }

  private async open(): Promise<void> {
    const generation = this.generation;
    const token = await this.token(this.fresh).catch(() => null);
    if (this.stopped || generation !== this.generation) return;
    if (!token) return this.retry();
    const ws = new this.Socket(this.url(), [PROTOCOL, token]);
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      this.fresh = false;
      this.setConnected(true);
      this.ping = setInterval(() => ws.readyState === ws.OPEN && ws.send('{"type":"ping"}'), PING_MS);
    };
    ws.onmessage = (m) => {
      let e: LiveEvent;
      try {
        e = JSON.parse(String(m.data)) as LiveEvent;
      } catch {
        return;
      }
      this.handlers.forEach((h) => h(e));
    };
    ws.onclose = (c) => {
      clearInterval(this.ping);
      if (this.ws !== ws) return;
      this.ws = null;
      // refused before opening (an expired token gives 403) or closed as expired: take a fresh token next time
      this.fresh = c.code === CLOSE_EXPIRED || !this.connected;
      this.setConnected(false);
      if (!this.stopped) this.retry(c.code === CLOSE_EXPIRED);
    };
  }

  private retry(now = false): void {
    this.attempt += 1;
    this.timer = setTimeout(() => void this.open(), now ? 0 : pause(this.attempt));
  }

  private setConnected(v: boolean): void {
    if (this.connected === v) return;
    this.connected = v;
    this.statusHandlers.forEach((h) => h(v));
  }
}
