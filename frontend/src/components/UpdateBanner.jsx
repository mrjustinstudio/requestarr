import { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router';
import { api } from '../api.js';
import { t } from '../i18n.js';

const DISMISSED = 'requestarr.update-dismissed';
const AGAIN_MS = 60 * 1000;

// For admins: a small line when a newer Requestarr is out, linking System >
// Updates and its release notes. Closing it hides it until the next version.
export default function UpdateBanner() {
  const [update, setUpdate] = useState(null);
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(DISMISSED);
    } catch {
      return null;
    }
  });

  // Asked again on a page change once a minute has passed, so Look now or
  // turning the check off on System, Updates shows here soon.
  const { pathname } = useLocation();
  const asked = useRef(0);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    if (Date.now() - asked.current < AGAIN_MS) return;
    asked.current = Date.now();
    api('/system/update')
      .then((u) => alive.current && setUpdate(u))
      .catch(() => {});
  }, [pathname]);

  if (!update?.newer || !update.latest || hidden === update.latest.version) return null;
  const close = () => {
    try {
      localStorage.setItem(DISMISSED, update.latest.version);
    } catch {
      // Private browsing: it just shows again next time.
    }
    setHidden(update.latest.version);
  };
  return (
    <div role="status"
      className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-amber-700 bg-amber-950/40 px-3 py-2 text-sm">
      <span className="mr-auto">
        {t('Requestarr {version} is out. You have {current}.', { version: update.latest.version, current: update.current })}{' '}
        <Link to="/system/updates" className="text-amber-300 underline">{t("What's new")}</Link>
      </span>
      <button type="button" className="btn-quiet -my-1" onClick={close} aria-label={t('Hide until the next version')}>
        {t('Hide')}
      </button>
    </div>
  );
}
