import { rm } from 'node:fs/promises';
import react from '@vitejs/plugin-react';
import type { Plugin } from 'vite';
import { defineConfig } from 'vitest/config';

/** The mock API is for development only, so its worker does not belong in a build. */
const withoutMockWorker: Plugin = {
  name: 'without-mock-worker',
  apply: 'build',
  closeBundle: () => rm('dist/mockServiceWorker.js', { force: true }),
};

export default defineConfig({
  plugins: [react(), withoutMockWorker],
  server: { port: 5183, strictPort: true },
  preview: { port: 5183, strictPort: true },
  build: { sourcemap: false, chunkSizeWarningLimit: 600 },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    maxWorkers: 2,
    restoreMocks: true,
    env: { VITE_API_URL: 'http://api.test' },
  },
});
