import { useCallback, useContext, useEffect, useLayoutEffect, useRef } from 'react';
import { UNSAFE_DataRouterContext as DataRouterContext, useBlocker } from 'react-router';
import { useConfirm } from '../confirm.js';
import { t } from '../i18n.js';

// In-app links away from a page (or an edit window) with changes ask
// first. Only a data router can hold a navigation back (the website has
// one; a test that draws a page in a plain router has no guard). Only one
// guard is drawn at a time: a Settings page's, or else an edit window's.
//
// ``saving``: a link clicked while the page saves waits for it, then goes if
// everything saved and asks if something didn't (or after SAVE_WAIT, if the
// save hangs). Closing the tab or reloading with changes: the browser asks.
const SAVE_WAIT = 10000;

export default function LeaveGuard(props) {
  const router = useContext(DataRouterContext);
  const { changed } = props;
  useEffect(() => {
    if (!changed) return undefined;
    const onLeave = (e) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', onLeave);
    return () => window.removeEventListener('beforeunload', onLeave);
  }, [changed]);
  return router ? <Blocker {...props} /> : null;
}

// ``state.leaving`` on a navigation (signing out) goes without asking.
function Blocker({ changed, saving = false }) {
  const ask = useConfirm();
  const blocker = useBlocker(
    useCallback(
      ({ currentLocation, nextLocation }) =>
        changed && !nextLocation.state?.leaving && currentLocation.pathname !== nextLocation.pathname,
      [changed],
    ),
  );
  const asking = useRef(false);
  const changedNow = useRef(changed);
  useLayoutEffect(() => {
    changedNow.current = changed;
  }, [changed]);
  useEffect(() => {
    if (blocker.state !== 'blocked' || asking.current) return undefined;
    // A moment's wait: a card that has just saved says it's clean in the
    // render after saving ends.
    const decide = setTimeout(() => {
      if (!changedNow.current) {
        blocker.proceed();
        return;
      }
      asking.current = true;
      ask({
        title: t('Leave without saving?'),
        body: t('The changes on this page are thrown away.'),
        confirm: t('Leave and discard'),
      }).then((leave) => {
        asking.current = false;
        if (leave) blocker.proceed();
        else blocker.reset();
      });
    }, saving ? SAVE_WAIT : 0);
    return () => clearTimeout(decide);
  }, [blocker, ask, saving, changed]);
  return null;
}
