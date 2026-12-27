import { useCallback, useEffect, useState } from 'react';
import { NavLink, Navigate, Route, Routes, useLocation } from 'react-router';
import { api } from './api.js';
import NavDrawer, { CloseIcon, FoldIcon, MENU_ID, MenuIcon, useSidebarCollapsed } from './components/NavDrawer.jsx';
import {
  AccountIcon, AlertsIcon, ApprovalsIcon, DiscoverIcon, LogsIcon, ProblemsIcon,
  ProfilesIcon, RequestsIcon, SearchIcon, SettingsIcon, SignOutIcon,
} from './icons.jsx';
import Setup from './pages/Setup.jsx';
import Login from './pages/Login.jsx';
import ChangePassword from './pages/ChangePassword.jsx';
import Home from './pages/Home.jsx';
import Users from './pages/Users.jsx';
import Logs from './pages/Logs.jsx';
import Settings from './pages/Settings.jsx';
import Search from './pages/Search.jsx';
import Requests from './pages/Requests.jsx';
import Approvals from './pages/Approvals.jsx';
import Problems from './pages/Problems.jsx';
import Alerts from './pages/Alerts.jsx';
import Account from './pages/Account.jsx';
import Avatar from './components/Avatar.jsx';
import TitlePage from './pages/Title.jsx';
import PersonPage from './pages/Person.jsx';
import BookPage from './pages/Book.jsx';
import AuthorPage from './pages/Author.jsx';
import SeriesPage from './pages/Series.jsx';
import ComicPage from './pages/Comic.jsx';

// requestarr.app's mark (public/favicon.svg) beside the name.
function Brand({ size = 'h-7 w-7', className = 'text-xl' }) {
  return (
    <span className={`flex items-center gap-2 font-semibold text-amber-400 ${className}`}>
      <img src="/favicon.svg" alt="" className={size} />
      Requestarr
    </span>
  );
}

function Shell({ title, children }) {
  return (
    <div className="flex min-h-dvh items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <h1 className="mb-6 flex justify-center">
          <Brand size="h-9 w-9" className="text-2xl" />
        </h1>
        <div className="card">
          <h2 className="mb-4 text-lg font-medium">{title}</h2>
          {children}
        </div>
        <p className="mt-4 text-center text-xs text-zinc-500">
          <a href="/privacy" className="hover:underline">Privacy</a>
        </p>
      </div>
    </div>
  );
}

function pages(user) {
  return [
    { to: '/', end: true, label: 'Discover', Icon: DiscoverIcon },
    { to: '/search', label: 'Search', Icon: SearchIcon },
    { to: '/requests', label: 'My requests', Icon: RequestsIcon },
    user.is_admin && { to: '/approvals', label: 'Approvals', Icon: ApprovalsIcon },
    { to: '/problems', label: 'Problems', Icon: ProblemsIcon },
    user.is_admin && { to: '/users', label: 'Profiles', Icon: ProfilesIcon },
    user.is_admin && { to: '/settings', label: 'Settings', Icon: SettingsIcon },
    user.is_admin && { to: '/logs', label: 'Logs', Icon: LogsIcon },
    { to: '/alerts', label: 'Alerts', Icon: AlertsIcon, counted: true },
    { to: '/account', label: 'My account', Icon: AccountIcon },
  ].filter(Boolean);
}

// The links, shared by the sidebar and the phone menu. Folded to icons,
// each keeps its name for screen readers and as a tooltip.
function NavLinks({ user, unread, folded = false }) {
  return pages(user).map(({ to, end, label, Icon, counted }) => (
    <NavLink
      key={to}
      to={to}
      end={end}
      title={folded ? label : undefined}
      className={({ isActive }) =>
        `relative flex min-h-[44px] items-center gap-3 rounded-md text-sm ${folded ? 'justify-center' : 'px-3'} ${
          isActive ? 'bg-zinc-800 text-amber-400' : 'text-zinc-300 hover:bg-zinc-800/60 hover:text-white'
        }`
      }
    >
      <Icon />
      <span className={folded ? 'sr-only' : 'flex-1'}>{label}</span>
      {counted && unread > 0 && (
        <span
          className={`rounded-full bg-amber-500 px-1.5 text-xs font-medium text-zinc-950 ${folded ? 'absolute right-1 top-1 text-[10px] leading-4' : ''}`}
          aria-label={`${unread} new`}
        >
          {unread}
        </span>
      )}
    </NavLink>
  ));
}

function SignOutButton({ onClick, folded = false }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={folded ? 'Sign out' : undefined}
      className={`flex min-h-[44px] w-full items-center gap-3 rounded-md text-sm text-zinc-300 hover:bg-zinc-800/60 hover:text-white ${folded ? 'justify-center' : 'px-3'}`}
    >
      <SignOutIcon />
      <span className={folded ? 'sr-only' : ''}>Sign out</span>
    </button>
  );
}

// From 768 px wide. The button at the bottom folds it to an icon rail.
function Sidebar({ user, unread, folded, onFold, onSignOut }) {
  const foldLabel = folded ? 'Expand sidebar' : 'Collapse sidebar';
  return (
    <aside
      className={`sticky top-0 hidden h-dvh shrink-0 flex-col border-r border-zinc-800 bg-zinc-950 md:flex ${folded ? 'w-16' : 'w-56'}`}
    >
      <div className={`flex h-14 shrink-0 items-center border-b border-zinc-800 ${folded ? 'justify-center' : 'px-4'}`}>
        {folded ? (
          <span>
            <img src="/favicon.svg" alt="" className="h-8 w-8" />
            <span className="sr-only">Requestarr</span>
          </span>
        ) : (
          <Brand />
        )}
      </div>
      <nav aria-label="Main" className="flex-1 space-y-1 overflow-y-auto p-2">
        <NavLinks user={user} unread={unread} folded={folded} />
      </nav>
      <div className="shrink-0 space-y-1 border-t border-zinc-800 p-2">
        {folded ? (
          <div className="flex justify-center py-1">
            <Avatar avatar={user.avatar} label={user.display_name || user.username} />
          </div>
        ) : (
          <p className="flex items-center gap-2 px-3 py-1 text-sm text-zinc-400">
            <Avatar avatar={user.avatar} />
            <span className="truncate">{user.display_name || user.username}</span>
          </p>
        )}
        <SignOutButton onClick={onSignOut} folded={folded} />
        <button
          type="button"
          onClick={onFold}
          aria-label={foldLabel}
          aria-expanded={!folded}
          title={foldLabel}
          className={`flex min-h-[44px] w-full items-center gap-3 rounded-md border border-zinc-700 bg-zinc-900 text-sm text-zinc-200 hover:border-zinc-500 hover:bg-zinc-800 hover:text-white ${folded ? 'justify-center' : 'px-3'}`}
        >
          <FoldIcon folded={folded} />
          {!folded && <span aria-hidden="true">Collapse</span>}
        </button>
      </div>
    </aside>
  );
}

// Under 768 px: a top bar with the name and the menu button, and the
// same links sliding in from the left.
function TopBar({ menuOpen, onMenu, unread }) {
  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-1 border-b border-zinc-800 bg-zinc-950/95 px-1 backdrop-blur-sm md:hidden">
      <button
        type="button"
        onClick={onMenu}
        aria-label="Open menu"
        data-menu-opener
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? MENU_ID : undefined}
        className="relative flex h-11 w-11 items-center justify-center rounded-md text-zinc-200 hover:bg-zinc-800"
      >
        <MenuIcon />
        {unread > 0 && <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-amber-500" aria-hidden="true" />}
      </button>
      <Brand size="h-6 w-6" className="text-lg" />
    </header>
  );
}

function MobileMenu({ open, onClose, user, unread, onSignOut }) {
  return (
    <NavDrawer open={open} onClose={onClose} label="Menu" className="border-r border-zinc-800 bg-zinc-950 text-zinc-100">
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-zinc-800 pl-4 pr-1">
        <Brand />
        <button
          type="button"
          onClick={onClose}
          aria-label="Close menu"
          className="flex h-11 w-11 items-center justify-center rounded-md text-zinc-300 hover:bg-zinc-800"
        >
          <CloseIcon />
        </button>
      </div>
      <nav aria-label="Main" className="flex-1 space-y-1 p-2">
        <NavLinks user={user} unread={unread} />
      </nav>
      <div className="shrink-0 space-y-1 border-t border-zinc-800 p-2">
        <p className="flex items-center gap-2 px-3 py-1 text-sm text-zinc-400">
          <Avatar avatar={user.avatar} />
          <span className="truncate">{user.display_name || user.username}</span>
        </p>
        <SignOutButton onClick={onSignOut} />
      </div>
    </NavDrawer>
  );
}

export default function App() {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [unread, setUnread] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);
  const [folded, setFolded] = useSidebarCollapsed('requestarr-sidebar-collapsed');
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  const { pathname } = useLocation();
  const userId = state?.user?.id;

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

  const signOut = async () => {
    await api('/auth/logout', { method: 'POST' }).catch(() => {});
    refresh();
  };

  if (error && !state) {
    return (
      <Shell title="Can't reach Requestarr">
        <p className="text-sm text-zinc-400">{error}</p>
        <button className="btn mt-4" onClick={refresh}>Try again</button>
      </Shell>
    );
  }
  if (!state) return <p className="p-8 text-zinc-400">Loading…</p>;

  if (state.setup_needed) {
    return (
      <Shell title="Make your admin profile">
        <Setup onDone={refresh} codeNeeded={!!state.setup_code_needed} />
      </Shell>
    );
  }
  const user = state.user;
  if (!user) {
    return (
      <Shell title="Sign in">
        <Login onDone={refresh} />
      </Shell>
    );
  }
  if (user.must_change_password) {
    return (
      <Shell title="Choose your own password">
        <p className="mb-4 text-sm text-zinc-400">
          Your password was set by an admin. Pick one only you know.
        </p>
        <ChangePassword onDone={refresh} />
      </Shell>
    );
  }

  return (
    // dvh, not vh: on phones and tablets 100vh is the height with the
    // browser's bars hidden, so a short page could still scroll a little.
    <div className="min-h-dvh md:flex">
      <Sidebar user={user} unread={unread} folded={folded} onFold={() => setFolded((f) => !f)} onSignOut={signOut} />
      <MobileMenu open={menuOpen} onClose={closeMenu} user={user} unread={unread} onSignOut={signOut} />
      <div className="min-w-0 flex-1">
        <TopBar menuOpen={menuOpen} onMenu={() => setMenuOpen(true)} unread={unread} />
        {/* As much room under a page as above it (more only where an iPhone's
            home bar needs it), so a page that fits the screen doesn't scroll. */}
        <main className="mx-auto w-full max-w-[2560px] px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-6 sm:px-6 lg:px-8">
          <Routes>
            <Route path="/" element={<Home user={user} />} />
            <Route path="/search" element={<Search />} />
            <Route path="/requests" element={<Requests />} />
            <Route path="/title/:kind/:id" element={<TitlePage />} />
            <Route path="/person/:id" element={<PersonPage />} />
            <Route path="/book/:provider/:id" element={<BookPage />} />
            <Route path="/author" element={<AuthorPage />} />
            <Route path="/series/:id" element={<SeriesPage />} />
            <Route path="/comic/:scope/:id" element={<ComicPage />} />
            {user.is_admin && <Route path="/approvals" element={<Approvals />} />}
            <Route path="/problems" element={<Problems me={user} />} />
            <Route path="/alerts" element={<Alerts onRead={setUnread} />} />
            <Route
              path="/account"
              element={<Account user={user} onChanged={refresh} onPasswordChanged={refresh} onDeleted={refresh} />}
            />
            {user.is_admin && <Route path="/users" element={<Users me={user} />} />}
            {user.is_admin && <Route path="/settings/*" element={<Settings />} />}
            {user.is_admin && <Route path="/logs" element={<Logs />} />}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
