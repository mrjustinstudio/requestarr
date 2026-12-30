import { api } from './api.js';
import { withBase } from './base.js';
import { t } from './i18n.js';

// Alerts in this browser (Web Push): the browser signs up with Requestarr's
// key, and public/sw.js shows each alert. Needs HTTPS (or localhost).

export function browserCanAlert() {
  return (
    typeof window !== 'undefined' &&
    window.isSecureContext === true &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  );
}

function keyBytes(b64) {
  const text = atob(b64.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (b64.length % 4)) % 4));
  return Uint8Array.from(text, (c) => c.charCodeAt(0));
}

function sameKey(sub, b64) {
  const had = sub.options?.applicationServerKey;
  if (!had) return false;
  const a = new Uint8Array(had);
  const b = keyBytes(b64);
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

async function current() {
  if (!browserCanAlert()) return null;
  const reg = await navigator.serviceWorker.getRegistration(withBase('/'));
  return reg ? reg.pushManager.getSubscription() : null;
}

// Whether this browser gets this profile's alerts now.
export async function browserIsOn() {
  const sub = await current();
  if (!sub) return false;
  return (await api('/account/browser/check', { method: 'POST', body: { endpoint: sub.endpoint } })).on;
}

export async function turnOnBrowser() {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    throw new Error(
      permission === 'denied'
        ? t("This browser blocks Requestarr's notifications. Allow them in the browser's settings for this site, then try again.")
        : t("Notifications weren't allowed."),
    );
  }
  const { public_key: key } = await api('/account/browser');
  const reg = await navigator.serviceWorker.register(withBase('/sw.js'), { scope: withBase('/') });
  await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (sub && !sameKey(sub, key)) {
    // Made with another key (a new server key): it can't take alerts.
    await sub.unsubscribe();
    sub = null;
  }
  sub = sub || (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) }));
  const { endpoint, keys } = sub.toJSON();
  return api('/account/browser', { method: 'POST', body: { endpoint, p256dh: keys?.p256dh, auth: keys?.auth } });
}

// Each time the website opens signed in: if this browser shows alerts, the
// server notes them as this sign-in's, so signing it out (here or from
// Where you're signed in) stops them. Nothing to do otherwise.
export async function linkBrowser() {
  try {
    const sub = await current();
    if (sub) await api('/account/browser/check', { method: 'POST', body: { endpoint: sub.endpoint } });
  } catch {
    // Alerts keep working as they were.
  }
}

// How long signing out waits for this browser's alerts to stop.
export const SIGN_OFF_WAIT_MS = 3000;

// Signing out: this browser stops getting this account's alerts, so the
// next person to use it doesn't see them. It never holds up the sign-out
// for long: the server also stops the alerts that belong to the sign-in
// it ends; this covers older ones. It unsubscribes even when the server
// can't be reached, and even when the alerts were another profile's (a
// browser holds one sign-in, so theirs isn't here): the server drops those
// the next time it can't reach this browser.
export async function signOffBrowser() {
  const work = (async () => {
    let sub;
    try {
      sub = await current();
    } catch {
      return;
    }
    if (!sub) return;
    try {
      await api('/account/browser/forget', { method: 'POST', body: { endpoint: sub.endpoint } });
    } catch {
      // Signing out goes on.
    }
    try {
      await sub.unsubscribe();
    } catch {
      // Nothing more to do.
    }
  })();
  let timer;
  const wait = new Promise((resolve) => {
    timer = setTimeout(resolve, SIGN_OFF_WAIT_MS);
  });
  await Promise.race([work, wait]);
  clearTimeout(timer);
}

export async function turnOffBrowser() {
  const sub = await current();
  if (!sub) return api('/account/alerts');
  const out = await api('/account/browser/forget', { method: 'POST', body: { endpoint: sub.endpoint } });
  await sub.unsubscribe().catch(() => {});
  return out;
}
