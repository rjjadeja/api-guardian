'use strict';

/* A small invoicing API that reports to API Guardian. */

const express = require('express');
// Added for API Guardian (1 of 2). In your project: require('@api-guardian/node')
const { guardian } = require('../../src');

const app = express();

// Added for API Guardian (2 of 2). The key comes from API_GUARDIAN_KEY.
app.use(guardian({ clientId: (req) => req.user, ownerId: (req) => req.owner }));

const TOKENS = new Map([
  ['demo-token-anna', 'anna'],
  ['demo-token-ben', 'ben'],
]);
const invoices = new Map(
  Array.from({ length: 50 }, (_, index) => index + 1).map((id) => [
    id,
    { id, owner: id % 2 ? 'anna' : 'ben', total: id * 10 },
  ]),
);

function signIn(req, res, next) {
  req.user = TOKENS.get((req.headers.authorization ?? '').replace(/^Bearer /, ''));
  if (!req.user) return res.status(401).json({ error: 'Unknown token' });
  next();
}

app.get('/health', (req, res) => res.json({ status: 'ok' }));

app.get('/invoices/:id', signIn, (req, res) => {
  const invoice = invoices.get(Number(req.params.id));
  if (!invoice) return res.status(404).json({ error: 'No such invoice' });
  req.owner = invoice.owner;
  res.json(invoice);
});

app.delete('/invoices/:id', signIn, (req, res) => {
  if (!invoices.delete(Number(req.params.id))) {
    return res.status(404).json({ error: 'No such invoice' });
  }
  res.sendStatus(204);
});

const port = Number(process.env.PORT ?? 3000);
app.listen(port, () => console.log(`Sample invoices on http://localhost:${port}`));
