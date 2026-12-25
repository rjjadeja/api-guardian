import { expect, test, type Page } from '@playwright/test';

async function openDemo(page: Page) {
  await page.goto('/login');
  // A sleeping free server needs a minute or two.
  await page.getByRole('button', { name: 'Open the demo' }).click({ timeout: 150_000 });
  await expect(page.getByRole('link', { name: 'Simulator' })).toBeVisible();
}

/** Stops a scenario that is still running and starts another one. */
async function run(page: Page, title: string) {
  await page.goto('/simulator');
  const stop = page.getByRole('button', { name: 'Stop' });
  const start = page.getByRole('button', { name: `Run ${title}` });
  await expect(start).toBeVisible();
  if (await stop.isVisible()) await stop.click();
  await start.click();
  await expect(stop).toBeVisible();
}

test('a mass deletion is flagged and can be marked as a false alarm', async ({ page }) => {
  test.setTimeout(420_000);
  await openDemo(page);
  await run(page, 'Bulk deletion');
  await expect(page.getByRole('link', { name: 'Open the incident' })).toBeVisible({
    timeout: 300_000,
  });
  await page.getByRole('button', { name: 'Stop' }).click();

  await page.goto('/detections');
  await page.getByRole('region', { name: 'Detections' }).getByRole('button').first().click();
  const drawer = page.getByRole('dialog');
  await drawer.getByRole('button', { name: 'False positive' }).click();
  await expect(drawer.getByText(/The threshold of .* on this service is now/)).toBeVisible();
});

test('an outage becomes an incident with a timeline and a report', async ({ page }) => {
  test.setTimeout(540_000);
  await openDemo(page);
  await run(page, 'Slow dependency and outage');
  const incident = page.getByRole('link', { name: 'Open the incident' });
  await expect(incident).toBeVisible({ timeout: 420_000 });
  await incident.click();
  await expect(page.getByRole('heading', { level: 1 })).not.toContainText('deletions');
  await expect(page.getByText('Timeline')).toBeVisible();
  const report = page.getByRole('region', { name: 'Investigation report' });
  const write = page.getByRole('button', { name: 'Write the report' });
  if (await write.isVisible()) await write.click();
  await expect(report).toContainText('What happened', { timeout: 60_000 });
});

test('the demo shows endpoints and recommended limits', async ({ page }) => {
  await openDemo(page);
  await page
    .getByRole('main')
    .getByRole('link', { name: 'Invoicing API', exact: true })
    .first()
    .click();
  await page.getByRole('link', { name: 'Endpoints' }).click();
  await expect(page.getByRole('row').nth(3)).toBeVisible();
  await page.getByRole('link', { name: 'Rate limits' }).click();
  const limits = page.getByRole('region', { name: 'Recommended limits' });
  await expect(limits.getByRole('listitem').first()).toContainText('per min');
});
