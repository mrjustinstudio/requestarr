// Signing in with Plex happens on plex.tv's own page. The page goes there
// and plex.tv sends it back to where it was; meanwhile Requestarr holds the
// sign-in under a handle, kept here in sessionStorage (this tab only), and
// asks whether plex.tv approved it.
//
// Whole-page trips, not a pop-up: the site's Cross-Origin-Opener-Policy
// cuts a pop-up off from its page once it goes to plex.tv, and on phones a
// pop-up is just another tab anyway.

import { useEffect, useRef, useState } from 'react';
import { api } from './api.js';
import { t } from './i18n.js';

const KEY = 'requestarr-plex';
// plex.tv's PINs, and Requestarr's handles, last 15 minutes.
const LIFETIME_MS = 15 * 60 * 1000;

// Tests swap this out: jsdom can't leave the page.
export const nav = { go: (url) => window.location.assign(url) };

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// purpose: "signin", "link" (link your own profile) or "connect" (an admin
// connecting Plex).
export async function startPlex(purpose) {
  const r = await api('/auth/plex/start', { method: 'POST', body: { purpose } });
  sessionStorage.setItem(KEY, JSON.stringify({ handle: r.handle, purpose, at: Date.now() }));
  const back = window.location.href.split('#')[0];
  nav.go(`${r.url}&forwardUrl=${encodeURIComponent(back)}`);
}

// The handle of a Plex sign-in this tab started for `purpose`, if one is
// waiting to be finished.
export function pendingPlex(purpose) {
  let saved;
  try {
    saved = JSON.parse(sessionStorage.getItem(KEY) || 'null');
  } catch {
    saved = null;
  }
  if (!saved || saved.purpose !== purpose) return null;
  if (!saved.handle || Date.now() - saved.at > LIFETIME_MS) {
    clearPlex();
    return null;
  }
  return saved.handle;
}

export function clearPlex() {
  sessionStorage.removeItem(KEY);
}

// Ask until plex.tv has approved it (normally the first time, since plex.tv
// only sends the page back once it's done), for about half a minute.
// `signal` (an AbortController's) stops asking: the person pressed Cancel.
// Then it resolves to null.
export async function finishPlex(handle, { tries = 15, wait = 2000, signal } = {}) {
  try {
    for (let i = 0; i < tries; i += 1) {
      if (signal?.aborted) return null;
      const r = await api('/auth/plex/check', { method: 'POST', body: { handle } });
      if (signal?.aborted) return null;
      if (!r.waiting) return r;
      await pause(wait);
    }
    throw new Error(t("Plex didn't say you signed in. Try again."));
  } finally {
    clearPlex();
  }
}

// One finish per handle, shared: React may run a page's effect twice.
const inFlight = new Map();

function finishOnce(handle) {
  if (!inFlight.has(handle)) {
    const controller = new AbortController();
    const promise = finishPlex(handle, { signal: controller.signal }).finally(() => inFlight.delete(handle));
    inFlight.set(handle, { promise, controller });
  }
  return inFlight.get(handle);
}

// For the page that started a Plex sign-in: when plex.tv sends the page
// back, finish it and hand the answer to onResult. `waiting` is true
// meanwhile; cancel() gives up.
export function usePlexReturn(purpose, onResult) {
  const [waiting, setWaiting] = useState(() => pendingPlex(purpose) !== null);
  const [error, setError] = useState(null);
  const handleRef = useRef(null);
  const resultRef = useRef(onResult);

  useEffect(() => {
    resultRef.current = onResult;
  }, [onResult]);

  useEffect(() => {
    const handle = pendingPlex(purpose);
    if (!handle) return undefined;
    handleRef.current = handle;
    let live = true;
    finishOnce(handle)
      .promise.then((r) => {
        if (live && r) resultRef.current(r);
      })
      .catch((e) => live && setError(e.message))
      .finally(() => live && setWaiting(false));
    return () => {
      live = false;
    };
  }, [purpose]);

  const cancel = () => {
    inFlight.get(handleRef.current)?.controller.abort();
    clearPlex();
    setWaiting(false);
  };

  return { waiting, error, setError, cancel };
}
