import path from 'node:path';

import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// The API runs on 8020 in development (8000 is taken on the dev machine).
const API_TARGET = process.env.VITE_API_TARGET || 'http://127.0.0.1:8020';

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(import.meta.dirname, 'src') },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: API_TARGET,
        rewrite: (p) => p.replace(/^\/api/, ''),
        // A CPU-hosted model can take a minute or more per question.
        timeout: 300_000,
        proxyTimeout: 300_000,
      },
    },
  },
});
