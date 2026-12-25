'use strict';

/* NestJS uses Express underneath. Decorators are called as functions, so no build is needed. */

require('reflect-metadata');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { Controller, Get, Module, NotFoundException, Param } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');
const { guardian } = require('../src');
const { startCollector } = require('./collector');

test('works inside a NestJS application', async () => {
  class InvoicesController {
    read(id) {
      if (id === '404') throw new NotFoundException();
      return { id };
    }
  }
  const method = Object.getOwnPropertyDescriptor(InvoicesController.prototype, 'read');
  Get(':id')(InvoicesController.prototype, 'read', method);
  Param('id')(InvoicesController.prototype, 'read', 0);
  Controller('invoices')(InvoicesController);
  class AppModule {}
  Module({ controllers: [InvoicesController] })(AppModule);

  const collector = await startCollector();
  const app = await NestFactory.create(AppModule, { logger: false });
  app.setGlobalPrefix('api');
  app.use(guardian({ key: 'agk_test', url: collector.url, flushIntervalMs: 50 }));
  await app.listen(0, '127.0.0.1');
  const base = await app.getUrl();
  assert.deepEqual(await (await fetch(`${base}/api/invoices/42`)).json(), { id: '42' });
  assert.equal((await fetch(`${base}/api/invoices/404`)).status, 404);
  const events = await collector.waitForEvents(2);
  assert.deepEqual(
    events.map((event) => [event.route, event.status]),
    [
      ['/api/invoices/{id}', 200],
      ['/api/invoices/{id}', 404],
    ],
  );
  await app.close();
  await collector.close();
});
