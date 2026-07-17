import { defineConfig } from 'vite';

const API_TARGET = process.env.VITE_API_URL || 'http://localhost:8000';

export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      '/admin': { target: API_TARGET, changeOrigin: true },
      '/api': { target: API_TARGET, changeOrigin: true },
      '/answer': { target: API_TARGET, changeOrigin: true },
      '/answer_stream': { target: API_TARGET, changeOrigin: true },
      '/chunk': { target: API_TARGET, changeOrigin: true },
      '/embed': { target: API_TARGET, changeOrigin: true },
      '/extract': { target: API_TARGET, changeOrigin: true },
      '/healthz': { target: API_TARGET, changeOrigin: true },
      '/ingest': { target: API_TARGET, changeOrigin: true },
      '/jobs': { target: API_TARGET, changeOrigin: true },
      '/normalize': { target: API_TARGET, changeOrigin: true },
      '/pipeline': { target: API_TARGET, changeOrigin: true },
      '/search': { target: API_TARGET, changeOrigin: true },
      '/ui': { target: API_TARGET, changeOrigin: true },
    },
  },
});
