import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, dispositionName, logout, qs, service } from './client';

afterEach(() => vi.restoreAllMocks());

describe('api client', () => {
  it('builds query strings without empty values', () => {
    expect(qs({ search: 'торт', kind: '', page: 2, x: undefined })).toBe('?search=%D1%82%D0%BE%D1%80%D1%82&page=2');
    expect(qs({})).toBe('');
  });
  it('maps DRF errors', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ name: ['Обовʼязкове поле.'] }), { status: 400 }),
    );
    const err = (await api('/ingredients/').catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.fieldErrors()).toEqual({ name: 'Обовʼязкове поле.' });
    expect(err.generic).toBe(true);
    expect(new ApiError(403, null).message).toBe('Недостатньо прав');
    const server = new ApiError(400, { detail: 'Помилка проведення: немає залишку' });
    expect(server.message).toBe('Помилка проведення: немає залишку');
    expect(server.generic).toBe(false);
  });
  it('flattens errors of nested rows', () => {
    const dict = new ApiError(400, { lines: { '0': { lot: ['Це поле не може бути null.'] } } });
    expect(dict.fieldErrors()).toEqual({ 'lines.0.lot': 'Це поле не може бути null.' });
    const list = new ApiError(400, { date: ['Обовʼязкове поле.'], lines: [{}, { qty: ['Більше нуля.'] }] });
    expect(list.fieldErrors()).toEqual({ date: 'Обовʼязкове поле.', 'lines.1.qty': 'Більше нуля.' });
    expect(new ApiError(400, { detail: 'x', lines: ['Додайте рядок.'] }).fieldErrors()).toEqual({
      lines: 'Додайте рядок.',
    });
  });
  it('keeps the session when the server is briefly unavailable during refresh', async () => {
    logout();
    localStorage.setItem('cakeerp.refresh', 'r1');
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html>deploy</html>', { status: 503 }));
    const err = (await api('/me/').catch((e: unknown) => e)) as ApiError;
    expect(err.status).toBe(503);
    expect(localStorage.getItem('cakeerp.refresh')).toBe('r1');
    vi.mocked(fetch).mockRejectedValue(new TypeError('Failed to fetch'));
    expect(((await api('/me/').catch((e: unknown) => e)) as ApiError).status).toBe(503);
    expect(localStorage.getItem('cakeerp.refresh')).toBe('r1');
  });
  it('shares one token refresh between queries that start together', async () => {
    logout();
    localStorage.setItem('cakeerp.refresh', 'r1');
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async (input) =>
        String(input).includes('/auth/refresh/')
          ? new Response(JSON.stringify({ access: 'a1' }), { status: 200 })
          : new Response(JSON.stringify({ ok: true }), { status: 200 }),
      );
    await Promise.all([api('/me/'), api('/recipes/'), api('/health/')]);
    const refreshes = fetchMock.mock.calls.filter(([url]) => String(url).includes('/auth/refresh/'));
    expect(refreshes).toHaveLength(1);
  });
  it('explains the rate limit in words', () => {
    expect(new ApiError(429, '<html>Just a moment</html>').message).toBe(
      'Забагато запитів поспіль, зачекайте кілька секунд',
    );
  });
  it('signs out only when the refresh token is rejected', async () => {
    logout();
    localStorage.setItem('cakeerp.refresh', 'expired');
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      async () => new Response(JSON.stringify({ detail: 'Token is invalid' }), { status: 401 }),
    );
    expect(((await api('/me/').catch((e: unknown) => e)) as ApiError).status).toBe(401);
    expect(localStorage.getItem('cakeerp.refresh')).toBeNull();
  });
  it('stores the rotated refresh token', async () => {
    logout();
    localStorage.setItem('cakeerp.refresh', 'r1');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) =>
      String(input).includes('/auth/refresh/')
        ? new Response(JSON.stringify({ access: 'a2', refresh: 'r2' }), { status: 200 })
        : new Response(JSON.stringify({ ok: true }), { status: 200 }),
    );
    await api('/me/');
    expect(localStorage.getItem('cakeerp.refresh')).toBe('r2');
  });
  it('retries with the token another tab has just rotated', async () => {
    logout();
    localStorage.setItem('cakeerp.refresh', 'old');
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      if (!String(input).includes('/auth/refresh/')) return new Response(JSON.stringify({ ok: true }), { status: 200 });
      if (String(init?.body).includes('"old"')) {
        localStorage.setItem('cakeerp.refresh', 'fresh'); // the neighbour tab won the race
        return new Response(JSON.stringify({ detail: 'blacklisted' }), { status: 401 });
      }
      return new Response(JSON.stringify({ access: 'a3', refresh: 'next' }), { status: 200 });
    });
    await api('/me/');
    expect(localStorage.getItem('cakeerp.refresh')).toBe('next');
    expect(fetchMock.mock.calls.filter(([url]) => String(url).includes('/auth/refresh/'))).toHaveLength(2);
  });
  it('revokes the refresh token on the server when signing out', () => {
    localStorage.setItem('cakeerp.refresh', 'bye');
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 204 }));
    logout();
    expect(localStorage.getItem('cakeerp.refresh')).toBeNull();
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe('/api/auth/logout/');
    expect(init?.body).toBe(JSON.stringify({ refresh: 'bye' }));
  });
});

describe('dispositionName', () => {
  it('prefers the UTF-8 name of the label service', () => {
    const header = `attachment; filename="____.pdf"; filename*=UTF-8''${encodeURIComponent('Торт_лист помилок.docx')}`;
    expect(dispositionName(header, 'x')).toBe('Торт_лист помилок.docx');
  });
  it('falls back to the plain name and then to the default', () => {
    expect(dispositionName('attachment; filename="report.pdf"', 'x')).toBe('report.pdf');
    expect(dispositionName(null, 'x.pdf')).toBe('x.pdf');
  });
});

describe('another service behind the same sign-in', () => {
  it('sends the request to its base and shows FastAPI validation errors', async () => {
    const fetch = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(
        new Response(JSON.stringify({ detail: [{ loc: ['body', 'layout'], msg: 'Field required' }] }), { status: 422 }),
      );
    const err = await service('/labels-api')
      .json('/audits', { method: 'POST', body: new FormData() })
      .catch((e: unknown) => e);
    expect(String(fetch.mock.calls[0][0])).toBe('/labels-api/audits');
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).message).toBe('Field required');
  });
});
