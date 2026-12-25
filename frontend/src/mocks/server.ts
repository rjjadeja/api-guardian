import { setupServer } from 'msw/node';

/** Each test file resets this server to a fresh world; see src/test/setup.ts. */
export const server = setupServer();
