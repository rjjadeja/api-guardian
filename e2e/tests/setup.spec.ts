import { expect, test } from '@playwright/test';

test('a new workspace creates a service and receives its first event', async ({
  page,
  request,
}) => {
  const tag = Date.now().toString(36);
  await page.goto('/signup');
  await page.getByLabel('Workspace name').fill(`Harbour ${tag}`);
  await page.getByLabel('Your name').fill('Test Owner');
  await page.getByLabel('Email').fill(`owner-${tag}@example.com`);
  await page.getByLabel('Password').fill('a-long-test-password');
  await page.getByRole('button', { name: 'Create workspace' }).click();

  await page.getByRole('button', { name: 'Add service' }).first().click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('Orders API');
  await dialog.getByRole('button', { name: 'Add service' }).click();
  await expect(page).toHaveURL(/\/services\/[0-9a-f-]{36}/);

  await page.goto(`${new URL(page.url()).pathname.split('/').slice(0, 3).join('/')}/setup`);
  await page.getByRole('button', { name: 'Create key' }).first().click();
  const form = page.getByRole('dialog');
  await form.getByLabel('Name').fill('Production');
  await form.getByRole('button', { name: 'Create key' }).click();
  await expect(page.getByText('Copy the key now')).toBeVisible();
  await expect(page.getByText('Waiting for the first event')).toBeAttached();
  const key = (
    await page
      .getByText(/^agk_[a-z0-9]{12}_[\w-]{43}$/)
      .first()
      .innerText()
  ).trim();

  const ingest = `${process.env.API_URL ?? 'http://localhost:8083'}/api/v1/ingest`;
  const send = (key: string) =>
    request.post(ingest, {
      headers: { 'X-Ingest-Key': key },
      data: {
        batch_id: crypto.randomUUID(),
        sent_at: new Date().toISOString(),
        sdk: { name: 'browser-test', version: '1.0.0' },
        events: [
          {
            ts: new Date().toISOString(),
            method: 'GET',
            route: '/orders/{id}',
            status: 200,
            latency_ms: 42,
            credentials_present: true,
          },
        ],
      },
    });
  expect((await send(`${key}x`)).status()).toBe(401);
  expect((await send(key)).status()).toBe(202);

  await page.reload();
  await expect(page.getByText(/First event received/)).toBeVisible({ timeout: 60_000 });
  await page.getByRole('link', { name: 'Endpoints' }).click();
  await expect(page.getByText('/orders/{id}').first()).toBeVisible({ timeout: 60_000 });
});
