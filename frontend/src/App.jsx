import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { NavLink, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router';
import { api } from './api.js';
import NavDrawer, { CloseIcon, FoldIcon, MENU_ID, MenuIcon, useSidebarCollapsed } from './components/NavDrawer.jsx';
import {
  ApprovalsIcon, DiscoverIcon, ProblemsIcon,
  FreeUpIcon, UsersIcon, RequestsIcon, SearchIcon, SettingsIcon, SystemIcon,
} from './icons.jsx';
import AccountMenu from './components/AccountMenu.jsx';
import Stopping from './components/Stopping.jsx';
import ShortcutsDialog from './components/Shortcuts.jsx';
import { useShortcuts } from './shortcuts.js';
import { useSystemCount } from './systemCount.js';
import Setup from './pages/Setup.jsx';
import Login from './pages/Login.jsx';
import ChangePassword from './pages/ChangePassword.jsx';
import Home from './pages/Home.jsx';
import UpdateBanner from './components/UpdateBanner.jsx';
import { LoadingLines, NotAllowed, NotFound, PageLoadProblem } from './components/PageStates.jsx';
import Confirm from './components/Confirm.jsx';
import Search from './pages/Search.jsx';
import Requests from './pages/Requests.jsx';
import Problems from './pages/Problems.jsx';
import Alerts from './pages/Alerts.jsx';
import Account from './pages/Account.jsx';
import TitlePage from './pages/Title.jsx';
import PersonPage from './pages/Person.jsx';
import BookPage from './pages/Book.jsx';
import AuthorPage from './pages/Author.jsx';
import SeriesPage from './pages/Series.jsx';
import ComicPage from './pages/Comic.jsx';
import ArtistPage from './pages/Artist.jsx';
import AlbumPage from './pages/Album.jsx';
import Toasts from './components/Toasts.jsx';
import { BASE, withBase } from './base.js';
import { SetUp } from './setUp.js';
import { linkBrowser, signOffBrowser } from './webPush.js';
import { currentLanguage, fileFor, setLanguage, t, tp, useLanguage } from './i18n.js';
import { lazyPage } from './lazyPage.js';

// The admin pages load when they're first opened, so the file every visit
// loads (sign-in, Discover, Requests, My account) stays small.
const Settings = lazyPage(() => import('./pages/Settings.jsx'));
const System = lazyPage(() => import('./pages/System.jsx'));
const Users = lazyPage(() => import('./pages/Users.jsx'));
const Approvals = lazyPage(() => import('./pages/Approvals.jsx'));
const FreeUp = lazyPage(() => import('./pages/FreeUp.jsx'));
// Opened straight at one of them: its code is fetched now, alongside the
// sign-in check, not after it. Keyed by the address's first part, as in the
// routes below.
const ADMIN_PAGES = new Map([
  ['settings', Settings],
  ['system', System],
  ['users', Users],
  ['approvals', Approvals],
  ['free-up', FreeUp],
]);
function startOwnPage(path = window.location.pathname) {
  const own = BASE && path.startsWith(`${BASE}/`) ? path.slice(BASE.length) : path;
  ADMIN_PAGES.get(own.split('/')[1])?.preload();
}
startOwnPage();
// Pointing at, touching or moving the keyboard to a menu link to one of
// them fetches its code too, so it's usually here by the click. Nothing is
// fetched before someone reaches for the menu, so other pages don't pay.
function fetchLinkedPage(event) {
  const href = event.target.closest?.('a[href]')?.getAttribute('href');
  if (href) startOwnPage(href);
}

// requestarr.app's mark (public/favicon.svg) beside the name.
function Brand({ size = 'h-7 w-7', className = 'text-xl' }) {
  return (
    <span className={`flex items-center gap-2 font-semibold text-amber-400 ${className}`}>
      <img src={withBase('/favicon.svg')} alt="" className={size} />
      Requestarr
    </span>
  );
}

function Shell({ title, children }) {
  return (
    // <main>: the one landmark, so a screen reader can jump straight to the form.
    <main className="flex min-h-dvh items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <h1 className="mb-6 flex justify-center">
          <Brand size="h-9 w-9" className="text-2xl" />
        </h1>
        <div className="card">
          <h2 className="mb-4 text-lg font-medium">{title}</h2>
          {children}
        </div>
        <p className="mt-4 text-center text-xs text-zinc-500">
          <a href={withBase(`/privacy?lang=${currentLanguage()}`)} className="underline">{t('Privacy')}</a>
        </p>
      </div>
    </main>
  );
}

// The sidebar's two parts (DESIGN-RULES C1): the person's own pages, then
// Admin, for admins and helpers only, with Settings then System last (B1.2).
// My account and Alerts are in the account menu at the top right. Problems
// is under Admin for whoever handles reports, and with the person's own
// pages for everyone else. System carries the count of what needs a look.
function sections(user, systemCount) {
  const handles = user.is_admin || !!user.rights?.problems;
  const problems = { to: '/problems', label: t('Problems'), Icon: ProblemsIcon };
  const mine = [
    { to: '/', end: true, label: t('Discover'), Icon: DiscoverIcon },
    { to: '/search', label: t('Search'), Icon: SearchIcon },
    { to: '/requests', label: t('My requests'), Icon: RequestsIcon },
    !handles && problems,
  ].filter(Boolean);
  const admin = [
    user.can_manage && { to: '/approvals', label: t('Approvals'), Icon: ApprovalsIcon },
    handles && problems,
    user.is_admin && { to: '/free-up', label: t('Free up space'), Icon: FreeUpIcon },
    (user.is_admin || user.rights?.users) && { to: '/users', label: t('Users'), Icon: UsersIcon },
    (user.is_admin || user.rights?.settings) && { to: '/settings', label: t('Settings'), Icon: SettingsIcon },
    user.is_admin && { to: '/system', label: t('System'), Icon: SystemIcon, count: systemCount },
  ].filter(Boolean);
  return [
    { key: 'mine', title: null, links: mine },
    admin.length > 0 && { key: 'admin', title: t('Admin'), links: admin },
  ].filter(Boolean);
}

function Links({ links, folded }) {
  return links.map(({ to, end, label, Icon, count = 0 }) => (
    <NavLink
      key={to}
      to={to}
      end={end}
      title={folded ? label : undefined}
      // With a count, the spoken name says it in words ("System, 2 need a look").
      aria-label={count > 0 ? `${label}, ${tp(count, '{n} needs a look', '{n} need a look')}` : undefined}
      className={({ isActive }) =>
        `relative flex min-h-[44px] items-center gap-3 rounded-md text-sm ${folded ? 'justify-center' : 'px-3'} ${
          isActive ? 'bg-zinc-800 text-amber-400' : 'text-zinc-300 hover:bg-zinc-800/60 hover:text-zinc-50'
        }`
      }
    >
      <Icon />
      <span className={folded ? 'sr-only' : 'flex-1'}>{label}</span>
      {count > 0 && (
        <span aria-hidden="true"
          className={folded
            ? 'absolute right-2 top-2 h-2.5 w-2.5 rounded-full bg-amber-400'
            : 'min-w-5 rounded-full bg-amber-400 px-1.5 text-center text-xs font-semibold leading-5 text-zinc-950'}>
          {folded ? null : count}
        </span>
      )}
    </NavLink>
  ));
}

// The links, shared by the sidebar and the phone menu. Folded to icons,
// each keeps its name for screen readers and as a tooltip, and a section's
// title becomes a line.
function NavLinks({ user, folded = false, idPrefix, systemCount = 0 }) {
  return sections(user, systemCount).map(({ key, title, links }) => (
    <Fragment key={key}>
      {title ? (
        <div role="group" aria-labelledby={`${idPrefix}-${key}`} className="space-y-1">
          <h2 id={`${idPrefix}-${key}`}
            className={folded ? 'sr-only' : 'px-3 pb-1 pt-4 text-xs font-semibold uppercase tracking-wide text-zinc-500'}>
            {title}
          </h2>
          {folded && <div aria-hidden="true" className="mx-2 my-2 border-t border-zinc-800" />}
          <Links links={links} folded={folded} />
        </div>
      ) : (
        <Links links={links} folded={folded} />
      )}
    </Fragment>
  ));
}

// From 768 px wide. The button at the bottom folds it to an icon rail.
function Sidebar({ user, folded, onFold, systemCount }) {
  const foldLabel = folded ? t('Expand sidebar') : t('Collapse sidebar');
  return (
    <aside
      className={`sticky top-0 hidden h-dvh shrink-0 flex-col border-r border-zinc-800 bg-zinc-950 md:flex ${folded ? 'w-16' : 'w-56'}`}
    >
      <div className={`flex h-14 shrink-0 items-center border-b border-zinc-800 ${folded ? 'justify-center' : 'px-4'}`}>
        {folded ? (
          <span>
            <img src={withBase('/favicon.svg')} alt="" className="h-8 w-8" />
            <span className="sr-only">Requestarr</span>
          </span>
        ) : (
          <Brand />
        )}
      </div>
      <nav aria-label={t('Main')} className="flex-1 space-y-1 overflow-y-auto p-2" onPointerOver={fetchLinkedPage} onFocus={fetchLinkedPage}>
        <NavLinks user={user} folded={folded} idPrefix="side" systemCount={systemCount} />
      </nav>
      <div className="shrink-0 space-y-1 border-t border-zinc-800 p-2">
        <button
          type="button"
          onClick={onFold}
          aria-label={foldLabel}
          aria-expanded={!folded}
          title={foldLabel}
          className={`flex min-h-[44px] w-full items-center gap-3 rounded-md border border-zinc-700 bg-zinc-900 text-sm text-zinc-200 hover:border-zinc-500 hover:bg-zinc-800 hover:text-zinc-50 ${folded ? 'justify-center' : 'px-3'}`}
        >
          <FoldIcon folded={folded} />
          {!folded && <span aria-hidden="true">{t('Collapse')}</span>}
        </button>
      </div>
    </aside>
  );
}

// The bar along the top: the account menu at the right (B1.4). Under
// 768 px it also has the menu button and the name, and the same links
// slide in from the left.
function TopBar({ menuOpen, onMenu, children }) {
  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-1 border-b border-zinc-800 bg-zinc-950/95 px-1 backdrop-blur-sm md:px-4">
      <button
        type="button"
        onClick={onMenu}
        aria-label={t('Open menu')}
        data-menu-opener
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? MENU_ID : undefined}
        className="relative flex h-11 w-11 items-center justify-center rounded-md text-zinc-200 hover:bg-zinc-800 md:hidden"
      >
        <MenuIcon />
      </button>
      <span className="md:hidden"><Brand size="h-6 w-6" className="text-lg" /></span>
      <div className="ml-auto">{children}</div>
    </header>
  );
}

function MobileMenu({ open, onClose, user, systemCount }) {
  return (
    <NavDrawer open={open} onClose={onClose} label={t('Menu')} className="border-r border-zinc-800 bg-zinc-950 text-zinc-100">
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-zinc-800 pl-4 pr-1">
        <Brand />
        <button
          type="button"
          onClick={onClose}
          aria-label={t('Close menu')}
          className="flex h-11 w-11 items-center justify-center rounded-md text-zinc-300 hover:bg-zinc-800"
        >
          <CloseIcon />
        </button>
      </div>
      <nav aria-label={t('Main')} className="flex-1 space-y-1 p-2" onPointerOver={fetchLinkedPage} onFocus={fetchLinkedPage}>
        <NavLinks user={user} idPrefix="drawer" systemCount={systemCount} />
      </nav>
    </NavDrawer>
  );
}

// Addresses from Overseerr and Jellyseerr, whose people may come here from
// an old bookmark after the move: the same title on Requestarr's own page.
function OldTitle({ kind }) {
  const { id } = useParams();
  return /^\d+$/.test(id) ? <Navigate to={`/title/${kind}/${id}`} replace /> : <NotFound />;
}

export default function App() {
  const language = useLanguage();
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [unread, setUnread] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);
  const [shortcuts, setShortcuts] = useState(false);
  const [stopping, setStopping] = useState(null);
  const [folded, setFolded] = useSidebarCollapsed('requestarr-sidebar-collapsed');
  const showShortcuts = useCallback(() => setShortcuts(true), []);
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const userId = state?.user?.id;

  useShortcuts(state?.user ? showShortcuts : null);
  const systemCount = useSystemCount(!!state?.user?.is_admin);

  // Back/forward or a redirect also closes the phone menu.
  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  const refresh = useCallback(async () => {
    try {
      setState(await api('/auth/status'));
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);
  // The profile's language (My account), or the server's.
  const wanted = state?.user?.place?.language;
  useEffect(() => {
    if (wanted && (fileFor(wanted) || currentLanguage() !== 'en')) setLanguage(wanted);
  }, [wanted]);
  const kinds = state?.kinds;
  const along = !!state?.user?.watch_along;
  const rights = state?.user?.rights || null;
  const setUp = useMemo(() => ({ kinds: kinds || null, along, rights, refresh }), [kinds, along, rights, refresh]);

  // The unread count next to Alerts, checked every minute.
  useEffect(() => {
    if (!userId) return undefined;
    let live = true;
    const tick = () =>
      api('/alerts/count')
        .then((r) => live && setUnread(r.unread))
        .catch(() => {});
    tick();
    const timer = setInterval(tick, 60000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [userId]);

  // This browser's alerts belong to this sign-in from now on (webPush.js).
  useEffect(() => {
    if (userId) linkBrowser();
  }, [userId]);

  // Whoever signs in next starts at Discover, not on the last page (which
  // might be one their role can't open). A Settings page with changes lets
  // this go without asking.
  // Who is signed in is asked again only once Discover is on screen: the
  // move there finishes a moment later (a transition), and a page asked
  // sooner would draw the old page for someone signed out ("Only admins
  // can open System") on the way.
  // The page on screen now: signing out waits on the server, and the person
  // may have moved to Discover meanwhile.
  const refreshOnArrival = useRef(false);
  const where = useRef(pathname);
  useEffect(() => {
    where.current = pathname;
    if (refreshOnArrival.current && pathname === '/') {
      refreshOnArrival.current = false;
      refresh();
    }
  }, [pathname, refresh]);
  const signedOut = () => {
    if (where.current === '/') {
      refresh();
      return;
    }
    refreshOnArrival.current = true;
    navigate('/', { replace: true, state: { leaving: true } });
  };
  const signOut = async () => {
    // This browser's alerts stop first, while it's still signed in.
    await signOffBrowser();
    const r = await api('/auth/logout', { method: 'POST' }).catch(() => null);
    // Signed in by a reverse proxy: sign out there too, or it signs you
    // straight back in.
    if (r?.sign_out_url) window.location.assign(r.sign_out_url);
    else signedOut();
  };
  // Signed in by a proxy with no sign-out address: signing out happens there.
  const canSignOut = !(state?.by_proxy && !state?.sign_out_url);

  if (stopping) return <Stopping what={stopping.what} waiting={stopping.waiting} boot={stopping.boot} />;
  if (error && !state) {
    return (
      <Shell title={t("Can't reach Requestarr")}>
        <p className="text-sm text-zinc-400">{error}</p>
        <button className="btn mt-4" onClick={refresh}>{t('Try again')}</button>
      </Shell>
    );
  }
  if (!state) {
    return (
      <div className="mx-auto max-w-2xl p-8">
        <LoadingLines />
      </div>
    );
  }

  if (state.setup_needed) {
    return (
      <Shell title={t('Make your admin account')}>
        <Setup onDone={refresh} codeNeeded={!!state.setup_code_needed} />
      </Shell>
    );
  }
  const user = state.user;
  if (!user) {
    return (
      <Shell title={t('Sign in')}>
        <Login onDone={refresh} media={state.media_sign_in || []} problem={state.proxy_problem} />
      </Shell>
    );
  }
  if (user.must_change_password) {
    return (
      <Shell title={t('Choose your own password')}>
        <p className="mb-4 text-sm text-zinc-400">
          {t('Your password was set by an admin. Pick one only you know.')}
        </p>
        <ChangePassword onDone={refresh} />
      </Shell>
    );
  }

  return (
    // dvh, not vh: on phones and tablets 100vh is the height with the
    // browser's bars hidden, so a short page could still scroll a little.
    // A new language draws every page again in it.
    <div key={language} className="min-h-dvh md:flex">
      <Toasts>
      <Confirm>
      <Sidebar user={user} folded={folded} onFold={() => setFolded((f) => !f)} systemCount={systemCount} />
      <MobileMenu open={menuOpen} onClose={closeMenu} user={user} systemCount={systemCount} />
      {shortcuts && <ShortcutsDialog onClose={() => setShortcuts(false)} />}
      <div className="min-w-0 flex-1">
        <TopBar menuOpen={menuOpen} onMenu={() => setMenuOpen(true)}>
          <AccountMenu user={user} unread={unread} stop={state.stop} onSignOut={canSignOut ? signOut : null}
            onChanged={refresh} onShortcuts={showShortcuts} onStopping={setStopping} />
        </TopBar>
        {/* As much room under a page as above it (more only where an iPhone's
            home bar needs it), so a page that fits the screen doesn't scroll. */}
        <main className="mx-auto w-full max-w-[2560px] px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-6 sm:px-6 lg:px-8">
          {user.is_admin && <UpdateBanner />}
          <SetUp.Provider value={setUp}>
          <PageLoadProblem where={pathname}>
          <Routes>
            <Route path="/" element={<Home user={user} />} />
            <Route path="/search" element={<Search isAdmin={user.is_admin} />} />
            <Route path="/requests" element={<Requests me={user} />} />
            <Route path="/title/:kind/:id" element={<TitlePage />} />
            <Route path="/person/:id" element={<PersonPage />} />
            <Route path="/book/:provider/:id" element={<BookPage />} />
            <Route path="/author" element={<AuthorPage />} />
            <Route path="/series/:id" element={<SeriesPage />} />
            <Route path="/comic/:scope/:id" element={<ComicPage />} />
            <Route path="/music/artist/:id" element={<ArtistPage canSetUp={!!(user.is_admin || user.rights?.settings)} />} />
            <Route path="/music/album/:id" element={<AlbumPage canSetUp={!!(user.is_admin || user.rights?.settings)} />} />
            {/* Pages a role can't open say so (DESIGN-RULES A3.7). */}
            <Route path="/approvals" element={user.can_manage ? <Approvals /> : (
              <NotAllowed title={t('Only admins and roles that approve requests can open Approvals')} />
            )} />
            <Route path="/free-up" element={user.is_admin ? <FreeUp /> : (
              <NotAllowed title={t('Only admins can free up space')} />
            )} />
            <Route path="/problems" element={<Problems me={user} />} />
            <Route path="/alerts" element={<Alerts onRead={setUnread} />} />
            <Route
              path="/account"
              element={<Account user={user} onChanged={refresh} onPasswordChanged={refresh} onDeleted={refresh} onSignedOut={signedOut} />}
            />
            <Route path="/users" element={user.is_admin || user.rights?.users ? <Users me={user} /> : (
              <NotAllowed title={t('Only admins and roles that manage users can open Users')} />
            )} />
            <Route path="/settings/*" element={user.is_admin || user.rights?.settings ? <Settings isAdmin={user.is_admin} /> : (
              <NotAllowed title={t('Only admins and roles that change settings can open Settings')} />
            )} />
            <Route path="/system/*" element={user.is_admin ? <System /> : <NotAllowed title={t('Only admins can open System')} />} />
            {/* Old address, from before System had its own pages. */}
            <Route path="/logs" element={user.is_admin ? <Navigate to="/system/logs" replace /> : (
              <NotAllowed title={t('Only admins can open System')} />
            )} />
            {/* Old addresses from Overseerr, Jellyseerr and Seerr. */}
            <Route path="/discover" element={<Navigate to="/" replace />} />
            <Route path="/login" element={<Navigate to="/" replace />} />
            <Route path="/profile" element={<Navigate to="/account" replace />} />
            <Route path="/movie/:id" element={<OldTitle kind="movie" />} />
            <Route path="/tv/:id" element={<OldTitle kind="tv" />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
          </PageLoadProblem>
          </SetUp.Provider>
        </main>
      </div>
      </Confirm>
      </Toasts>
    </div>
  );
}
