import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { useConfirm } from '../confirm.js';
import { dateTimeText, whenText } from '../dates.js';
import { t } from '../i18n.js';
import { useToast } from '../toasts.js';
import { signOffBrowser } from '../webPush.js';
import { LoadingLines } from '../components/PageStates.jsx';

// My account: every browser, phone and TV signed in to this account.
// Signing one out ends it on the server, so a lost phone or a copied cookie
// stops working at once, and stops its alerts; signing out everywhere keeps
// the password.
function signInName(row) {
  return row.label || (row.kind === 'app' ? t('The phone or TV app') : t('A browser'));
}

function whenLine(row, show) {
  return t('Signed in {first} · last used {last}', { first: show(row.signed_in_at), last: show(row.last_used_at) });
}

export default function SignIns({ onSignedOut, onLoaded }) {
  const ask = useConfirm();
  const toast = useToast();
  const heading = useRef(null);
  const [rows, setRows] = useState(null);
  // Some alerts are from before they belonged to a sign-in.
  const [older, setOlder] = useState(false);
  // Signed in by a reverse proxy: this browser isn't on the list.
  const [proxy, setProxy] = useState(false);
  const [error, setError] = useState(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(null);

  // The page above makes a new one each time it draws: kept here so the
  // list isn't fetched again each time.
  const signedOut = useRef(onSignedOut);
  useEffect(() => {
    signedOut.current = onSignedOut;
  }, [onSignedOut]);

  // Signed out from another device meanwhile: off to the sign-in page.
  const gone = (err) => {
    if (err.status !== 401) return false;
    signedOut.current();
    return true;
  };

  // Each one loads the list again.
  const [loads, setLoads] = useState(0);
  const load = () => setLoads((n) => n + 1);
  useEffect(() => {
    api('/auth/sign-ins')
      .then((d) => {
        setRows(d.sign_ins);
        setOlder(Boolean(d.older_alerts));
        setProxy(Boolean(d.proxy));
      })
      .catch((err) => {
        if (err.status === 401) {
          signedOut.current();
          return;
        }
        setError(err.message);
        setFailed(true);
      })
      .finally(() => onLoaded?.('signins'));
  }, [loads, onLoaded]);

  const end = async (row) => {
    setBusy(row.id);
    setError(null);
    try {
      // This browser: its alerts stop too, as with Sign out.
      if (row.current) await signOffBrowser();
      await api(`/auth/sign-ins/${row.id}`, { method: 'DELETE' });
      if (row.current) {
        signedOut.current();
        return;
      }
      setRows((all) => all.filter((r) => r.id !== row.id));
      toast.done(t('{where} is signed out.', { where: signInName(row) }));
      // Its button is gone: keep the place on the card.
      heading.current?.focus();
    } catch (err) {
      if (gone(err)) return;
      setError(err.message);
      if (err.status === 404) load();
    }
    setBusy(null);
  };

  const everywhere = async () => {
    const yes = await ask({
      title: t('Sign out everywhere?'),
      body: proxy
        ? t("Every phone, TV and other browser signed in to your account is signed out. Their alerts stop, this browser's too: phones get them again when they sign in, browsers when alerts are turned on there again.")
        : t('Every browser, phone and TV signed in to your account is signed out, this one too. Their alerts stop: phones get them again when they sign in, browsers when alerts are turned on there again. Your password stays the same.'),
      confirm: t('Sign out everywhere'),
    });
    if (!yes) return;
    setBusy('all');
    setError(null);
    try {
      await signOffBrowser();
      const r = await api('/auth/logout-everywhere', { method: 'POST' });
      // Signed in by a reverse proxy: sign out there too, if it has an
      // address, or it signs this browser straight back in.
      if (r?.sign_out_url) {
        window.location.assign(r.sign_out_url);
        return;
      }
      if (!proxy) {
        signedOut.current();
        return;
      }
      toast.done(t('Everywhere else is signed out.'));
      setBusy(null);
      load();
    } catch (err) {
      if (gone(err)) return;
      setError(err.message);
      setBusy(null);
    }
  };

  return (
    <section className="card max-w-lg space-y-3" aria-labelledby="sign-ins-head">
      <div>
        <h2 id="sign-ins-head" ref={heading} tabIndex={-1} className="text-lg font-medium">{t("Where you're signed in")}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t("Every browser, phone and TV signed in to your account. Sign out one you've lost or don't use. Signing out everywhere keeps your password.")}
        </p>
      </div>
      {rows === null && !error && <LoadingLines label={t("Where you're signed in")} count={2} />}
      {rows && rows.length === 0 && <p className="text-sm text-zinc-400">{t('Nothing else is signed in to your account.')}</p>}
      {rows && rows.length > 0 && (
        <ul aria-label={t("Where you're signed in")} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
              <div className="mr-auto min-w-0">
                <p>
                  {signInName(row)}
                  {row.current && (
                    <span className="ml-2 rounded bg-amber-500/15 px-1.5 py-0.5 text-xs text-amber-300">{t('This browser')}</span>
                  )}
                </p>
                <p className="text-xs text-zinc-400" title={whenLine(row, dateTimeText)}>
                  {whenLine(row, whenText)}
                </p>
              </div>
              <button type="button" className="btn-quiet" disabled={busy !== null} onClick={() => end(row)}
                aria-label={row.current ? t('Sign out this browser') : t('Sign out: {where}', { where: signInName(row) })}>
                {t('Sign out')}
              </button>
            </li>
          ))}
        </ul>
      )}
      {rows && rows.length > 0 && proxy && <p className="text-xs text-zinc-400">{t("This browser is signed in through your proxy, so it isn't on the list.")}</p>}
      {rows && older && <p className="text-xs text-zinc-400">{t('Older alerts may not stop when you sign one out.')}</p>}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex flex-wrap gap-2">
        {failed && (
          <button
            type="button"
            className="btn-quiet"
            onClick={() => {
              setError(null);
              setFailed(false);
              load();
            }}
          >
            {t('Try again')}
          </button>
        )}
        {!failed && (
          <button type="button" className="btn-quiet" disabled={busy !== null || rows === null} onClick={everywhere}>
            {t('Sign out everywhere')}
          </button>
        )}
      </div>
    </section>
  );
}
