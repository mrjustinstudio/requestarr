import { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router';
import Bell from 'lucide-react/icons/bell';
import Check from 'lucide-react/icons/check';
import ChevronLeft from 'lucide-react/icons/chevron-left';
import ChevronRight from 'lucide-react/icons/chevron-right';
import Keyboard from 'lucide-react/icons/keyboard';
import Languages from 'lucide-react/icons/languages';
import LogOut from 'lucide-react/icons/log-out';
import Power from 'lucide-react/icons/power';
import RotateCcw from 'lucide-react/icons/rotate-ccw';
import SunMoon from 'lucide-react/icons/sun-moon';
import UserRound from 'lucide-react/icons/user-round';
import { api } from '../api.js';
import { TRANSLATED, t, tp } from '../i18n.js';
import { languageName } from '../place.js';
import { RESTART_POLICY } from '../restart.js';
import { useToast } from '../toasts.js';
import { THEME_CHOICES, setThemeChoice, themeChoice } from '../theme.js';
import Avatar from './Avatar.jsx';
import { ConfirmDialog } from './Dialog.jsx';
import { dialogOpen } from '../dialogs.js';
import { LoadingLines } from './PageStates.jsx';

export const ACCOUNT_MENU_ID = 'account-menu';

// The languages the website's own words come in, as the profile setting
// saves them (TMDB's codes), each named in its own language.
const MENU_LANGUAGES = [
  ['en-US', 'en'],
  ['de-DE', 'de'],
  ['es-ES', 'es'],
  ['fr-FR', 'fr'],
  ['pt-BR', 'pt-BR'],
];

function ownName(code) {
  try {
    const name = new Intl.DisplayNames([code], { type: 'language' }).of(code) || code;
    return name.charAt(0).toLocaleUpperCase(code) + name.slice(1);
  } catch {
    return code;
  }
}

const ITEM =
  'flex min-h-11 w-full items-center gap-3 rounded-md px-3 text-left text-sm text-zinc-200 hover:bg-zinc-800 hover:text-zinc-50 focus:bg-zinc-800 focus:outline-hidden';
const ICON = { size: 18, 'aria-hidden': true, className: 'shrink-0 text-zinc-400' };
const MENU_ITEM = { role: 'menuitem', tabIndex: -1, className: ITEM };
const RADIO = { role: 'menuitemradio', tabIndex: -1, className: ITEM };

function Line() {
  return <div role="separator" className="my-1 border-t border-zinc-800" />;
}

// The round picture at the top right (DESIGN-RULES B1.4 and C1): My
// account, Alerts, Theme, Language, Keyboard shortcuts, then Restart (or
// Shut down) for admins, then Sign out. Arrows move, Home and End jump,
// Esc closes and goes back to the picture, Tab leaves.
export default function AccountMenu({ user, unread = 0, stop, onSignOut, onChanged, onShortcuts, onStopping }) {
  const { pathname } = useLocation();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [panel, setPanel] = useState('main');
  // The part Back returns from, so its item gets focus again.
  const [from, setFrom] = useState(null);
  const [place, setPlace] = useState(null);
  const [placeError, setPlaceError] = useState(null);
  const [asking, setAsking] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  // Any page change (a link, Back, the / key) closes it for good, so it
  // never comes back open on its own.
  const [shownOn, setShownOn] = useState(pathname);
  if (shownOn !== pathname) {
    setShownOn(pathname);
    setOpen(false);
    setPanel('main');
    setFrom(null);
  }
  const box = useRef(null);
  const menu = useRef(null);
  const button = useRef(null);
  const name = user.display_name || user.username;

  const close = (back = true) => {
    setOpen(false);
    setPanel('main');
    setFrom(null);
    if (back) button.current?.focus();
  };

  const show = (part) => {
    if (part === 'language') {
      // Read afresh each time: My account may have changed the country.
      setPlace(null);
      setPlaceError(null);
    }
    setFrom(null);
    setPanel(part);
  };

  const back = () => {
    setFrom(panel);
    setPanel('main');
  };

  // The first item gets focus when it opens and when a part changes; after
  // Back, the item that opened that part.
  useEffect(() => {
    if (!open) return;
    const again = from && menu.current?.querySelector(`[data-opens="${from}"]`);
    (again || menu.current?.querySelector('[role^="menuitem"]'))?.focus();
  }, [open, panel, from]);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => {
      if (box.current && !box.current.contains(e.target) && !dialogOpen()) close(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  useEffect(() => {
    if (!open || panel !== 'language' || place || placeError) return undefined;
    let live = true;
    api('/account/place')
      .then((p) => live && setPlace(p))
      .catch((err) => live && setPlaceError(err.message));
    return () => {
      live = false;
    };
  }, [open, panel, place, placeError]);

  const onKey = (e) => {
    // Alt+Left and the like belong to the browser.
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const list = [...(menu.current?.querySelectorAll('[role^="menuitem"]') || [])];
    const at = list.indexOf(document.activeElement);
    const go = (i) => {
      e.preventDefault();
      list[(i + list.length) % list.length]?.focus();
    };
    if (e.key === 'ArrowDown') go(at + 1);
    else if (e.key === 'ArrowUp') go(at < 0 ? list.length - 1 : at - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(list.length - 1);
    else if (e.key === 'ArrowRight' && document.activeElement?.dataset.opens) {
      e.preventDefault();
      show(document.activeElement.dataset.opens);
    } else if (e.key === 'ArrowLeft' && panel !== 'main') {
      e.preventDefault();
      back();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === 'Tab') {
      close(false);
    } else if (e.key === ' ' && document.activeElement?.tagName === 'A') {
      // Space works on every item, links included.
      e.preventDefault();
      document.activeElement.click();
    }
  };

  const pickTheme = (choice) => {
    setThemeChoice(choice);
    close();
  };

  const pickLanguage = async (code) => {
    // Only offered once the profile's place has loaded, so its country is kept as it is.
    const region = place.region || null;
    close();
    try {
      await api('/account/place', { method: 'PUT', body: { language: code, region } });
      onChanged?.();
    } catch (err) {
      toast.failed(err.message);
    }
  };

  const ask = (what) => {
    setError(null);
    // Focus on the picture first, so the window gives it back on Cancel.
    close();
    setAsking(what);
  };

  const stopNow = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api(asking === 'restart' ? '/system/restart' : '/system/shutdown', { method: 'POST' });
      setAsking(null);
      onStopping?.({ what: r.stopping, waiting: r.waiting_for || [], boot: r.boot || null });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const theme = open && panel === 'theme' ? themeChoice() : null;
  const languages = MENU_LANGUAGES.filter(([, file]) => file === 'en' || TRANSLATED.includes(file));
  const current = place?.language || null;
  const otherCurrent = current && !languages.some(([code]) => code === current);

  return (
    <div ref={box} className="relative">
      <button ref={button} type="button" onClick={() => (open ? close() : setOpen(true))}
        className="relative flex h-11 w-11 items-center justify-center rounded-full hover:bg-zinc-800"
        aria-label={unread > 0 ? tp(unread, 'Account menu, {n} new alert', 'Account menu, {n} new alerts', { n: unread }) : t('Account menu')}
        aria-haspopup="menu" aria-expanded={open} aria-controls={open ? ACCOUNT_MENU_ID : undefined}>
        <Avatar avatar={user.avatar} size={32} />
        {unread > 0 && <span className="absolute right-1 top-1 h-2.5 w-2.5 rounded-full bg-fill ring-2 ring-zinc-950" aria-hidden="true" />}
      </button>
      {open && (
        // tabIndex -1: a click on the name or a gap keeps the keys working.
        <div ref={menu} onKeyDown={onKey} tabIndex={-1}
          className="absolute right-0 top-full z-50 mt-2 max-h-[calc(100dvh-4.5rem)] w-72 overflow-y-auto rounded-lg border border-zinc-800 bg-zinc-950 p-2 shadow-2xl focus:outline-hidden">
          {panel === 'main' && (
            <div className="flex items-center gap-3 border-b border-zinc-800 px-2 pb-3 pt-1">
              <Avatar avatar={user.avatar} size={40} />
              <div className="min-w-0">
                <p className="truncate font-medium" title={name}>{name}</p>
                {user.is_admin && <p className="text-xs text-zinc-500">{t('Admin')}</p>}
              </div>
            </div>
          )}
          <div id={ACCOUNT_MENU_ID} role="menu" aria-label={t('Account menu')} className={panel === 'main' ? 'pt-1' : ''}>
          {panel === 'main' && (
            <>
              <Link to="/account" {...MENU_ITEM} onClick={() => close(false)}>
                <UserRound {...ICON} />{t('My account')}
              </Link>
              <Link to="/alerts" {...MENU_ITEM} onClick={() => close(false)}>
                <Bell {...ICON} />
                <span className="flex-1">{t('Alerts')}</span>
                {unread > 0 && (
                  <span className="rounded-full bg-fill px-1.5 text-xs font-medium text-black" aria-label={t('{n} new', { n: unread })}>{unread}</span>
                )}
              </Link>
              <button type="button" {...MENU_ITEM} onClick={() => show('theme')} data-opens="theme">
                <SunMoon {...ICON} /><span className="flex-1">{t('Theme')}</span><ChevronRight {...ICON} />
              </button>
              <button type="button" {...MENU_ITEM} onClick={() => show('language')} data-opens="language">
                <Languages {...ICON} /><span className="flex-1">{t('Language')}</span><ChevronRight {...ICON} />
              </button>
              <button type="button" {...MENU_ITEM} onClick={() => { close(); onShortcuts?.(); }}>
                <Keyboard {...ICON} /><span className="flex-1">{t('Keyboard shortcuts')}</span>
                <kbd className="rounded border border-zinc-700 px-1.5 text-xs text-zinc-400">?</kbd>
              </button>
              {user.is_admin && stop && (
                <>
                  <Line />
                  {stop === 'restart' ? (
                    <button type="button" {...MENU_ITEM} onClick={() => ask('restart')}>
                      <RotateCcw {...ICON} />{t('Restart')}
                    </button>
                  ) : (
                    <button type="button" {...MENU_ITEM} onClick={() => ask('shut_down')}>
                      <Power {...ICON} />{t('Shut down')}
                    </button>
                  )}
                </>
              )}
              {onSignOut && (
                <>
                  <Line />
                  <button type="button" {...MENU_ITEM} onClick={() => { close(false); onSignOut(); }}>
                    <LogOut {...ICON} />{t('Sign out')}
                  </button>
                </>
              )}
            </>
          )}
          {panel === 'theme' && (
            <>
              <button type="button" {...MENU_ITEM} onClick={back}>
                <ChevronLeft {...ICON} />{t('Back')}
              </button>
              <Line />
              {THEME_CHOICES.map(([key, word]) => (
                <button key={key} type="button" {...RADIO} aria-checked={theme === key} onClick={() => pickTheme(key)}>
                  <span className="flex w-[18px] justify-center">{theme === key && <Check size={18} aria-hidden="true" className="text-amber-400" />}</span>
                  {t(word)}
                </button>
              ))}
            </>
          )}
          {panel === 'language' && (
            <>
              <button type="button" {...MENU_ITEM} onClick={back}>
                <ChevronLeft {...ICON} />{t('Back')}
              </button>
              {place && (
                <>
                  <Line />
                  <button type="button" {...RADIO} aria-checked={!current} onClick={() => pickLanguage(null)}>
                    <span className="flex w-[18px] justify-center">{!current && <Check size={18} aria-hidden="true" className="text-amber-400" />}</span>
                    {place.server?.language
                      ? t("The server's: {name}", { name: languageName(place.server.language) })
                      : t("The server's")}
                  </button>
                  {otherCurrent && (
                    <button type="button" {...RADIO} aria-checked={true} onClick={() => close()}>
                      <span className="flex w-[18px] justify-center"><Check size={18} aria-hidden="true" className="text-amber-400" /></span>
                      {languageName(current)}
                    </button>
                  )}
                  {languages.map(([code]) => (
                    <button key={code} type="button" lang={code} {...RADIO} aria-checked={current === code} onClick={() => pickLanguage(code)}>
                      <span className="flex w-[18px] justify-center">{current === code && <Check size={18} aria-hidden="true" className="text-amber-400" />}</span>
                      {ownName(code === 'pt-BR' ? 'pt-BR' : code.split('-')[0])}
                    </button>
                  ))}
                  <Line />
                  <Link to="/account" {...MENU_ITEM} onClick={() => close(false)}>
                    <span className="w-[18px]" />{t('More languages on My account')}
                  </Link>
                </>
              )}
            </>
          )}
          </div>
          {panel === 'language' && !place && (
            placeError
              ? <p className="px-3 py-2 text-sm text-red-400" role="alert">{placeError}</p>
              : <div className="px-3 py-2"><LoadingLines count={2} /></div>
          )}
        </div>
      )}
      {asking && (
        <ConfirmDialog
          title={asking === 'restart' ? t('Restart Requestarr?') : t('Shut down Requestarr?')}
          confirm={asking === 'restart' ? t('Restart') : t('Shut down')}
          danger={asking !== 'restart'}
          busy={busy}
          onConfirm={stopNow}
          onCancel={() => setAsking(null)}>
          <p>
            {asking === 'restart'
              ? t("It lets a running backup or timer finish first, then starts again. This page reloads by itself when it's back.")
              : t('It lets a running backup or timer finish first, then stops. To use it again, start it on the server.')}
          </p>
          {asking === 'restart' && <p className="text-zinc-400">{t(RESTART_POLICY)}</p>}
          {error && <p role="alert" className="text-red-400">{error}</p>}
        </ConfirmDialog>
      )}
    </div>
  );
}
