import { useEffect, useState } from 'react';
import { withBase } from '../base.js';
import { t } from '../i18n.js';
import { RESTART_POLICY } from '../restart.js';

// Every 1.5 s, and "taking long" after 3 minutes (a backup can hold it up
// for two).
export const CHECK_MS = 1500;
export const LATE_MS = 180000;

// The run's id when Requestarr answers ('?' when it answers without one,
// say signed out), or null while it doesn't. Health says only ok and the
// version, so an admin's status is asked instead.
async function answers() {
  try {
    const wait = typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? { signal: AbortSignal.timeout(5000) } : {};
    const r = await fetch(withBase('/api/auth/status'), { cache: 'no-store', ...wait });
    if (!r.ok) return null;
    const body = await r.json().catch(() => ({}));
    return body.boot || '?';
  } catch {
    return null;
  }
}

// After Restart or Shut down (the account menu): the page is replaced by
// this. Restart reloads the page by itself once Requestarr answers with a
// new run id (boot), or answers again after going away.
export default function Stopping({ what, waiting = [], boot = null, every = CHECK_MS, late = LATE_MS }) {
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    if (what !== 'restart') return undefined;
    let live = true;
    let wentAway = false;
    let timer;
    const started = Date.now();
    const tick = async () => {
      const now = await answers();
      if (!live) return;
      if (!now) wentAway = true;
      // The old run answering (even after a missed answer) isn't back yet.
      // A new run is; so is an answer without an id after it went away.
      else if (boot ? now !== boot && (now !== '?' || wentAway) : wentAway) {
        window.location.reload();
        return;
      }
      if (Date.now() - started >= late) setSlow(true);
      timer = setTimeout(tick, every);
    };
    timer = setTimeout(tick, every);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [what, boot, every, late]);

  return (
    <div className="flex min-h-dvh items-center justify-center px-4">
      <div className="card w-full max-w-md space-y-3" role="status" aria-live="polite">
        {what === 'restart' ? (
          <>
            <h1 className="text-2xl font-semibold leading-tight">{t('Restarting…')}</h1>
            {waiting.length > 0 && (
              <p className="text-sm text-zinc-300">{t('Letting this finish first: {list}.', { list: waiting.join(', ') })}</p>
            )}
            <p className="text-sm text-zinc-400">{t('This page reloads by itself when Requestarr is back.')}</p>
            {slow && (
              <>
                <p className="text-sm text-amber-300">{t("Requestarr hasn't come back yet. Check it on the server.")}</p>
                <p className="text-sm text-zinc-400">{t(RESTART_POLICY)}</p>
                <button type="button" className="btn-quiet" onClick={() => window.location.reload()}>{t('Reload')}</button>
              </>
            )}
          </>
        ) : (
          <>
            <h1 className="text-2xl font-semibold leading-tight">{t('Requestarr is shutting down')}</h1>
            {waiting.length > 0 && (
              <p className="text-sm text-zinc-300">{t('Letting this finish first: {list}.', { list: waiting.join(', ') })}</p>
            )}
            <p className="text-sm text-zinc-400">{t('To use it again, start it on the server.')}</p>
          </>
        )}
      </div>
    </div>
  );
}
