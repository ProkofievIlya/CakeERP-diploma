/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        // libraries change rarely: a separate chunk stays in the browser cache between releases
        codeSplitting: {
          groups: [
            { name: 'react', test: /node_modules[\\/](react|react-dom|react-router|scheduler)[\\/]/ },
            // pdf.js is loaded only when a large PDF layout has to be rasterized in the browser
            { name: 'pdfjs', test: /node_modules[\\/]pdfjs-dist[\\/]/ },
            { name: 'vendor', test: /node_modules[\\/]/ },
          ],
        },
      },
    },
  },
  server: {
    proxy: {
      '/api': process.env.VITE_API_PROXY ?? 'http://localhost:8000',
      // label service (FastAPI, services/labels): /labels-api/jobs → http://localhost:8100/jobs
      '/labels-api': {
        target: process.env.VITE_LABELS_PROXY ?? 'http://localhost:8100',
        rewrite: (path) => path.replace(/^\/labels-api/, ''),
      },
      // live events (WebSockets): the backend must run under ASGI (uvicorn), see docs/DEVELOPMENT.md
      '/ws': { target: process.env.VITE_API_PROXY ?? 'http://localhost:8000', ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    exclude: ['e2e/**', 'node_modules/**'],
  },
});
