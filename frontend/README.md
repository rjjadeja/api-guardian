# Dashboard

React and TypeScript interface of API Guardian. The API types are generated from
[`docs/api/openapi.yaml`](../docs/api/openapi.yaml).

## Run it

```sh
npm install
npm run dev:mock   # without a backend, against a mock API in the browser
npm run dev        # against the API at VITE_API_URL, http://localhost:8083 by default
```

Both use <http://localhost:5183>. With the mock API any password works for `admin@example.com`,
`demo@example.com` (analyst) and `viewer@example.com`.

To change the settings, copy `.env.example` to `.env.local`.

## Check it

```sh
npm run lint
npm run typecheck
npm test
npm run build
```

Run `npm run generate:api` after a change of the contract.

## Container

```sh
docker build --build-arg VITE_API_URL=http://localhost:8083 -t api-guardian-web .
docker run --rm -p 5183:8080 api-guardian-web
```

The build arguments end up in the public bundle. The server listens on port 8080 as a user without
privileges. The API has to list the address of the dashboard in `CORS_ALLOWED_ORIGINS`.

## Layout

| Folder         | Content                                                             |
| -------------- | ------------------------------------------------------------------- |
| `src/api`      | client, session, live stream and queries                            |
| `src/features` | one folder per area of the interface                                |
| `src/charts`   | chart components and the preparation of their data                  |
| `src/ui`       | shared components                                                   |
| `src/mocks`    | mock API with made-up data, used in tests and by `npm run dev:mock` |
