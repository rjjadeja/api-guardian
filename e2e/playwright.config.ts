import { defineConfig } from '@playwright/test';

/** Runs against docker compose by default. WEB_URL points it at another installation. */
export default defineConfig({
  testDir: 'tests',
  timeout: 120_000,
  expect: { timeout: 15_000 },
  // Only one scenario can run in the demo at a time, so the tests take turns.
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    actionTimeout: 15_000,
    baseURL: process.env.WEB_URL ?? 'http://localhost:5183',
    // An installed browser such as msedge or chrome saves the download of one.
    channel: process.env.BROWSER_CHANNEL,
    viewport: { width: 1440, height: 900 },
    locale: 'en-IN',
    timezoneId: 'Asia/Kolkata',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
