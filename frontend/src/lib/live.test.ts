import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CLOSE_EXPIRED, LiveClient, liveUrl, pause, PROTOCOL, type LiveEvent } from './live';

class FakeSocket {
  static all: FakeSocket[] = [];
  readonly OPEN = 1;
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((c: { code: number }) => void) | null = null;
  constructor(
    public url: string,
    public protocols: string[],
  ) {
    FakeSocket.all.push(this);
  }
  send(s: string) {
    this.sent.push(s);
  }
  close(code = 1000) {
    this.onclose?.({ code });
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
}

describe('live events', () => {
  beforeEach(() => {
    FakeSocket.all = [];
  });
  afterEach(() => vi.useRealTimers());

  it('builds the socket address', () => {
    expect(liveUrl({ protocol: 'https:', host: 'erp.example.com' }, '')).toBe('wss://erp.example.com/ws/live/');
    expect(liveUrl({ protocol: 'http:', host: 'localhost:5173' }, '')).toBe('ws://localhost:5173/ws/live/');
    expect(liveUrl({ protocol: 'https:', host: 'x' }, 'wss://api.example.com/ws/live/')).toBe(
      'wss://api.example.com/ws/live/',
    );
  });

  it('waits longer after each failure, up to 30 s', () => {
    expect([1, 2, 3, 4, 10].map(pause)).toEqual([1000, 2000, 4000, 8000, 30000]);
  });

  it('sends the token as a subprotocol, passes events on and reconnects with a fresh token', async () => {
    vi.useFakeTimers();
    const token = vi.fn(async (fresh: boolean) => (fresh ? 'fresh' : 'old'));
    const c = new LiveClient(token, () => 'ws://x/ws/live/', FakeSocket as unknown as typeof WebSocket);
    const events: LiveEvent[] = [];
    const statuses: boolean[] = [];
    c.on((e) => events.push(e));
    c.onStatus((s) => statuses.push(s));
    c.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeSocket.all).toHaveLength(1);
    const ws = FakeSocket.all[0];
    expect(ws.protocols).toEqual([PROTOCOL, 'old']);
    ws.open();
    expect(c.connected).toBe(true);
    ws.onmessage?.({ data: '{"type":"notification","id":1,"level":"INFO","title":"Нове","link":""}' });
    ws.onmessage?.({ data: 'not json' });
    expect(events).toEqual([{ type: 'notification', id: 1, level: 'INFO', title: 'Нове', link: '' }]);
    vi.advanceTimersByTime(25_000);
    expect(ws.sent).toEqual(['{"type":"ping"}']);
    // the token expired: reconnect at once with a fresh one
    ws.close(CLOSE_EXPIRED);
    expect(c.connected).toBe(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeSocket.all).toHaveLength(2);
    expect(FakeSocket.all[1].protocols).toEqual([PROTOCOL, 'fresh']);
    expect(statuses).toEqual([true, false]);
    c.stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('a quick stop and start (React StrictMode) opens one socket', async () => {
    vi.useFakeTimers();
    const c = new LiveClient(
      async () => 't',
      () => 'ws://x',
      FakeSocket as unknown as typeof WebSocket,
    );
    c.start();
    c.stop();
    c.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeSocket.all).toHaveLength(1);
    c.stop();
  });

  it('without a token it does not connect but tries again later', async () => {
    vi.useFakeTimers();
    const token = vi.fn().mockResolvedValue(null);
    const c = new LiveClient(token, () => 'ws://x', FakeSocket as unknown as typeof WebSocket);
    c.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(token).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(token).toHaveBeenCalledTimes(2);
    expect(FakeSocket.all).toHaveLength(0);
    c.stop();
  });
});
