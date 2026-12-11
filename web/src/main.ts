// SPDX-License-Identifier: Apache-2.0
import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';
import { app } from './lib/state.svelte';
import { reloadOnServiceWorkerUpdate } from './lib/sw-update';
import { TRANSPORTS } from './transport-registry';

mount(App, { target: document.getElementById('app')! });
app.start(TRANSPORTS);

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  reloadOnServiceWorkerUpdate(navigator.serviceWorker, () => window.location.reload());
  navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch((e) => {
    // Most often: the session expired and the proxy redirected the script request.
    console.warn('service worker registration failed', e);
  });
}
