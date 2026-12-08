import { defineConfig, devices } from '@playwright/test';

// End-to-end tests of the technologist's main scenarios (see docs/TESTING.md).
// The servers start by themselves: Django on :8000 with demo data and Vite on :5173 with /api proxied to it.
// Set E2E_BASE_URL to run against an already running stand (the servers are not started then).
const baseURL = process.env.E2E_BASE_URL ?? 'http://localhost:5173';
const python = process.env.E2E_PYTHON ?? 'python';
const ci = !!process.env.CI;

export default defineConfig({
  testDir: './e2e',
  // the scenarios change shared demo data: one worker keeps them independent of the order
  workers: 1,
  fullyParallel: false,
  forbidOnly: ci,
  retries: ci ? 1 : 0,
  timeout: 30_000,
  expect: { timeout: 10_000 },
  reporter: ci ? [['github'], ['html', { open: 'never' }]] : [['list']],
  use: {
    baseURL,
    locale: 'uk-UA',
    timezoneId: 'Europe/Kyiv',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : [
        {
          command: `${python} manage.py migrate --noinput && ${python} manage.py seed_demo && ${python} -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000`,
          cwd: '../backend',
          url: 'http://127.0.0.1:8000/api/health/',
          env: { CELERY_EAGER: '1', DJANGO_DEBUG: '1' },
          reuseExistingServer: !ci,
          timeout: 180_000,
          stdout: 'pipe',
        },
        {
          command: 'npx vite --port 5173 --strictPort',
          url: 'http://localhost:5173/',
          env: { VITE_API_PROXY: 'http://127.0.0.1:8000' },
          reuseExistingServer: !ci,
          timeout: 60_000,
        },
      ],
});
