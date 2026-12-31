/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig(({ command }) => ({
  // The build writes its own files as ./name: the server turns that into the
  // URL base it runs under (REQUESTARR_URL_BASE), or / at the root.
  base: command === 'build' ? './' : '/',
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:7979',
    },
  },
  build: {
    outDir: '../backend/requestarr/static',
    emptyOutDir: true,
    // build-manifest.json, beside index.html (a plain name, so the image's
    // install keeps it like the other site files): the server reads it to
    // name an admin page's own files in the page opened at its address
    // (main.py, page_files).
    manifest: 'build-manifest.json',
  },
  test: {
    environment: 'happy-dom',
    globals: true,
    setupFiles: ['./src/test-setup.js'],
    include: ['src/**/*.test.{js,jsx}'],
    css: false,
  },
}));
