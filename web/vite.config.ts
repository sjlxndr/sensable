// SPDX-License-Identifier: Apache-2.0
/// <reference types="vitest/config" />
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { svelteTesting } from '@testing-library/svelte/vite';
import { defineConfig } from 'vite';
import { VitePWA } from 'vite-plugin-pwa';

export default defineConfig({
  plugins: [
    svelte(),
    // Sets up @testing-library/svelte when vitest runs; build and dev are untouched. Its
    // cleanup loads from src/testing/setup.ts instead: the plugin names its own setup file by
    // its real path, and through a linked node_modules (AGENTS.md) vitest will not load it.
    svelteTesting({ autoCleanup: false }),
    VitePWA({
      // Custom service worker (push + notificationclick); Workbox injects the precache list.
      strategies: 'injectManifest',
      srcDir: 'src',
      filename: 'sw.ts',
      injectRegister: false, // registered in main.ts: no inline script, keeps CSP strict
      manifestFilename: 'manifest.webmanifest',
      includeAssets: ['favicon.ico', 'icons/apple-touch-icon.png'],
      manifest: {
        id: '/',
        name: 'zbui',
        short_name: 'zbui',
        description: 'Zigbee sensor monitoring and alerts',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        orientation: 'any',
        background_color: '#0f1416',
        theme_color: '#0f1416',
        icons: [
          { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png' },
          {
            src: '/icons/icon-maskable-512.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'maskable',
          },
        ],
      },
      injectManifest: {
        globPatterns: ['**/*.{js,css,html,svg,png,ico,webmanifest}'],
        rollupFormat: 'iife', // classic worker: widest browser support
      },
    }),
  ],
  test: { setupFiles: ['src/testing/setup.ts'] },
  build: { target: 'es2022', sourcemap: false, assetsInlineLimit: 0 }, // no data: URIs
  server: {
    // `npm run dev` against a backend on :8000 started with ZBUI_AUTH_VERIFIER=lan-only
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
});
