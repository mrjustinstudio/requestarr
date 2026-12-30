import { describe, expect, it, vi, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within, cleanup } from '@testing-library/react';
import { useState } from 'react';
import { Link, MemoryRouter } from 'react-router';
import App from './App.jsx';
import NavDrawer, { useSidebarCollapsed } from './components/NavDrawer.jsx';
import Stopping from './components/Stopping.jsx';

afterEach(() => {
  document.body.style.overflow = '';
  localStorage.clear();
});

// ---------- the phone menu on its own ----------

function Harness() {
  const [open, setOpen] = useState(false);
  return (
    <MemoryRouter>
      <button type="button" data-menu-opener onClick={() => setOpen(true)}>Open menu</button>
      <NavDrawer open={open} onClose={() => setOpen(false)} label="Menu">
        <button type="button" onClick={() => setOpen(false)}>Close menu</button>
        <Link to="/search">Search</Link>
        <Link to="/requests">My requests</Link>
      </NavDrawer>
    </MemoryRouter>
  );
}

function openMenu() {
  const opener = screen.getByRole('button', { name: 'Open menu' });
  opener.focus();
  fireEvent.click(opener);
  return { opener, menu: screen.getByRole('dialog', { name: 'Menu' }) };
}

describe('phone menu', () => {
  it('opens with focus inside and stops the page scrolling', () => {
    render(<Harness />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const { menu } = openMenu();
    expect(menu).toHaveAttribute('aria-modal', 'true');
    expect(within(menu).getByRole('button', { name: 'Close menu' })).toHaveFocus();
    expect(document.body.style.overflow).toBe('hidden');
  });

  it('closes on Esc and gives focus back to the menu button', () => {
    render(<Harness />);
    const { opener } = openMenu();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    expect(document.body.style.overflow).toBe('');
  });

  it('gives focus back to the menu button even when a tap never focused it', () => {
    // Safari doesn't focus a button on a tap, so the menu can't count on
    // what had focus when it opened.
    render(<Harness />);
    const opener = screen.getByRole('button', { name: 'Open menu' });
    document.body.focus();
    fireEvent.click(opener);
    expect(screen.getByRole('dialog', { name: 'Menu' })).toBeDefined();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(opener).toHaveFocus();
  });

  it('closes on a backdrop tap', () => {
    render(<Harness />);
    openMenu();
    fireEvent.click(screen.getByTestId('menu-backdrop'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('closes when a link is chosen', () => {
    render(<Harness />);
    const { menu } = openMenu();
    fireEvent.click(within(menu).getByRole('link', { name: 'My requests' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps Tab inside the menu', () => {
    render(<Harness />);
    const { menu } = openMenu();
    const close = within(menu).getByRole('button', { name: 'Close menu' });
    const last = within(menu).getByRole('link', { name: 'My requests' });
    last.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(close).toHaveFocus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(last).toHaveFocus();
  });
});

describe('folded sidebar', () => {
  function Fold() {
    const [folded, setFolded] = useSidebarCollapsed('test-fold');
    return <button type="button" onClick={() => setFolded((f) => !f)}>{folded ? 'folded' : 'open'}</button>;
  }

  it('is remembered in this browser', () => {
    render(<Fold />);
    fireEvent.click(screen.getByRole('button', { name: 'open' }));
    expect(localStorage.getItem('test-fold')).toBe('1');
    cleanup();
    render(<Fold />);
    expect(screen.getByRole('button', { name: 'folded' })).toBeInTheDocument();
  });
});

// ---------- the whole app ----------

const admin = { id: 1, username: 'Boss', display_name: null, is_admin: true, can_manage: true, must_change_password: false };

function reply(status, body) {
  return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
}

function renderApp(user = admin, routes = {}, path = '/requests') {
  const all = {
    'GET /api/auth/status': { setup_needed: false, user },
    'GET /api/alerts/count': { unread: 2 },
    ...routes,
  };
  const fetchMock = vi.fn((url, init = {}) => {
    const found = all[`${init.method || 'GET'} ${url}`];
    const body = typeof found === 'function' ? found() : found;
    return body === undefined ? reply(404, { detail: 'no mock' }) : reply(200, body);
  });
  vi.stubGlobal('fetch', fetchMock);
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
  return fetchMock;
}

describe('app shell', () => {
  it('has a menu button that opens every page link, the admin ones under Admin', async () => {
    renderApp();
    const opener = await screen.findByRole('button', { name: 'Open menu' });
    expect(opener).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(opener);
    expect(opener).toHaveAttribute('aria-expanded', 'true');
    const menu = screen.getByRole('dialog', { name: 'Menu' });
    for (const name of ['Discover', 'Search', 'My requests']) {
      expect(within(menu).getByRole('link', { name })).toBeInTheDocument();
    }
    const admin = within(menu).getByRole('group', { name: 'Admin' });
    for (const name of ['Approvals', 'Problems', 'Users', 'Settings', 'System']) {
      expect(within(admin).getByRole('link', { name })).toBeInTheDocument();
    }
    // My account, Alerts and Sign out live in the account menu now.
    for (const name of ['My account', 'Alerts']) expect(within(menu).queryByRole('link', { name })).not.toBeInTheDocument();
    expect(within(menu).queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument();
    fireEvent.click(within(menu).getByRole('link', { name: 'Search' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('keeps admin pages out of a user\'s menu, with Problems among their own', async () => {
    renderApp({ ...admin, is_admin: false, can_manage: false });
    fireEvent.click(await screen.findByRole('button', { name: 'Open menu' }));
    const menu = screen.getByRole('dialog', { name: 'Menu' });
    expect(within(menu).getByRole('link', { name: 'Problems' })).toBeInTheDocument();
    expect(within(menu).queryByRole('group', { name: 'Admin' })).not.toBeInTheDocument();
    for (const name of ['Approvals', 'Users', 'Settings', 'Logs']) {
      expect(within(menu).queryByRole('link', { name })).not.toBeInTheDocument();
    }
  });

  it('folds the sidebar to icons and remembers it', async () => {
    renderApp();
    const fold = await screen.findByRole('button', { name: 'Collapse sidebar' });
    expect(fold).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(fold);
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    expect(localStorage.getItem('requestarr-sidebar-collapsed')).toBe('1');
    // Folded links keep their names for screen readers and as tooltips.
    const side = screen.getAllByRole('navigation', { name: 'Main' })[0];
    expect(within(side).getByRole('link', { name: 'Search' })).toHaveAttribute('title', 'Search');
  });
});

// ---------- the account menu (DESIGN-RULES B1.4) ----------

async function openAccount(name = 'Account menu, 2 new alerts') {
  const button = await screen.findByRole('button', { name });
  button.focus();
  fireEvent.click(button);
  return { button, menu: screen.getByRole('menu', { name: 'Account menu' }) };
}

const menuItems = (menu) => [...menu.querySelectorAll('[role^="menuitem"]')];
const itemNames = (menu) => menuItems(menu).map((el) => el.textContent.trim());

describe('account menu', () => {
  it('holds My account, Alerts, Theme, Language, shortcuts, Restart and Sign out, in that order', async () => {
    renderApp(admin, { 'GET /api/auth/status': { setup_needed: false, user: admin, stop: 'restart' } });
    const { menu } = await openAccount();
    await waitFor(() => expect(within(menu).getByLabelText('2 new')).toBeInTheDocument());
    expect(itemNames(menu)).toEqual(['My account', 'Alerts2', 'Theme', 'Language', 'Keyboard shortcuts?', 'Restart', 'Sign out']);
    // The name sits above the list, outside role=menu.
    expect(within(menu.parentElement).getByText('Boss')).toBeInTheDocument();
    expect(within(menu).queryByText('Boss')).not.toBeInTheDocument();
  });

  it('moves with the arrows and closes on Esc, back on the picture', async () => {
    renderApp();
    const { button, menu } = await openAccount();
    const items = menuItems(menu);
    await waitFor(() => expect(items[0]).toHaveFocus());
    fireEvent.keyDown(items[0], { key: 'ArrowDown' });
    expect(items[1]).toHaveFocus();
    fireEvent.keyDown(items[1], { key: 'End' });
    expect(items[items.length - 1]).toHaveFocus();
    fireEvent.keyDown(items[items.length - 1], { key: 'ArrowDown' });
    expect(items[0]).toHaveFocus();
    fireEvent.keyDown(items[0], { key: 'ArrowUp' });
    expect(items[items.length - 1]).toHaveFocus();
    fireEvent.keyDown(document.activeElement, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('opens Theme with the right arrow and goes back to it with the left', async () => {
    renderApp();
    const { menu } = await openAccount();
    const theme = within(menu).getByRole('menuitem', { name: 'Theme' });
    theme.focus();
    fireEvent.keyDown(theme, { key: 'ArrowRight' });
    const back = await within(menu).findByRole('menuitem', { name: 'Back' });
    await waitFor(() => expect(back).toHaveFocus());
    fireEvent.keyDown(back, { key: 'ArrowLeft' });
    await waitFor(() => expect(within(menu).getByRole('menuitem', { name: 'Theme' })).toHaveFocus());
  });

  it('closes when Tab leaves it', async () => {
    renderApp();
    const { menu } = await openAccount();
    await waitFor(() => expect(menuItems(menu)[0]).toHaveFocus());
    fireEvent.keyDown(menuItems(menu)[0], { key: 'Tab' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('keeps the keys working after a click on the name', async () => {
    renderApp();
    const { button, menu } = await openAccount();
    const panel = menu.parentElement;
    panel.focus();
    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('shows no Restart to someone who isn\'t an admin', async () => {
    renderApp({ ...admin, is_admin: false, can_manage: false }, {
      'GET /api/auth/status': { setup_needed: false, user: { ...admin, is_admin: false, can_manage: false }, stop: 'restart' },
    });
    const { menu } = await openAccount();
    expect(within(menu).queryByRole('menuitem', { name: 'Restart' })).not.toBeInTheDocument();
    expect(within(menu).queryByRole('menuitem', { name: 'Shut down' })).not.toBeInTheDocument();
  });

  it('signs out', async () => {
    const fetchMock = renderApp(admin, { 'POST /api/auth/logout': {} });
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/auth/logout' && i?.method === 'POST')).toBe(true),
    );
  });

  // The next person to sign in on this browser starts at Discover, not on
  // the admin page the last one was on (which would say they can't open it).
  it('signs out to Discover', async () => {
    let who = admin;
    const plain = { ...admin, id: 2, username: 'kid', is_admin: false, can_manage: false };
    renderApp(admin, {
      'GET /api/auth/status': () => ({ setup_needed: false, user: who }),
      'POST /api/auth/logout': () => {
        who = plain;
        return {};
      },
    }, '/system/events');
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Sign out' }));
    // Discover loads behind it: give it time on a busy test run.
    await waitFor(() => expect(screen.queryAllByRole('link', { name: 'System' })).toHaveLength(0), { timeout: 4000 });
    expect(screen.queryByRole('heading', { name: 'Only admins can open System' })).not.toBeInTheDocument();
  });


  it('signing out never shows the page it left as refused on the way', async () => {
    let who = admin;
    const plain = { ...admin, id: 2, username: 'kid', is_admin: false, can_manage: false };
    renderApp(admin, {
      'GET /api/auth/status': () => ({ setup_needed: false, user: who }),
      'POST /api/auth/logout': () => {
        who = plain;
        return {};
      },
    }, '/system/events');
    // The old page would draw for someone signed out if who is signed in
    // came back before Discover was on screen.
    let seen = false;
    const obs = new MutationObserver(() => {
      if (document.body.textContent.includes('Only admins can open System')) seen = true;
    });
    obs.observe(document.body, { subtree: true, childList: true, characterData: true });
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() => expect(screen.queryAllByRole('link', { name: 'System' })).toHaveLength(0), { timeout: 4000 });
    await new Promise((r) => setTimeout(r, 300));
    obs.disconnect();
    expect(seen).toBe(false);
  });

  it('signed in by a proxy, Sign out goes to its sign-out address', async () => {
    const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => {});
    const out = 'https://auth.example.com/logout';
    renderApp(admin, {
      'GET /api/auth/status': { setup_needed: false, user: admin, by_proxy: true, sign_out_url: out },
      'POST /api/auth/logout': { ok: true, sign_out_url: out },
    });
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(out));
    assign.mockRestore();
  });

  it('signed in by a proxy with no sign-out address, there is no Sign out', async () => {
    renderApp(admin, { 'GET /api/auth/status': { setup_needed: false, user: admin, by_proxy: true, sign_out_url: null } });
    const { menu } = await openAccount();
    expect(within(menu).queryByRole('menuitem', { name: 'Sign out' })).not.toBeInTheDocument();
  });

  it('switches the theme', async () => {
    renderApp();
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Theme' }));
    expect(within(menu).getByRole('menuitemradio', { name: 'System' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Light' }));
    expect(localStorage.getItem('requestarr.theme')).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    localStorage.removeItem('requestarr.theme');
    document.documentElement.dataset.theme = 'dark';
  });

  it('picks a language for the profile, keeping its country', async () => {
    const fetchMock = renderApp(admin, {
      'GET /api/account/place': { language: null, region: 'GB', server: { language: 'en-US', region: 'US' } },
      'PUT /api/account/place': { ok: true },
    });
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Language' }));
    const server = await within(menu).findByRole('menuitemradio', { name: /^The server's/ });
    expect(server).toHaveAttribute('aria-checked', 'true');
    for (const name of ['English', 'Deutsch', 'Español', 'Français', 'Português (Brasil)']) {
      expect(within(menu).getByRole('menuitemradio', { name })).toHaveAttribute('aria-checked', 'false');
    }
    expect(within(menu).getByRole('menuitem', { name: 'More languages on My account' })).toHaveAttribute('href', '/account');
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Deutsch' }));
    await waitFor(() => {
      const put = fetchMock.mock.calls.find(([u, i]) => u === '/api/account/place' && i?.method === 'PUT');
      expect(JSON.parse(put[1].body)).toEqual({ language: 'de-DE', region: 'GB' });
    });
  });

  it('reads the profile\'s language afresh each time, so a new country is kept', async () => {
    let region = 'GB';
    const fetchMock = renderApp(admin, { 'PUT /api/account/place': { ok: true } });
    const base = fetchMock.getMockImplementation();
    fetchMock.mockImplementation((url, init = {}) =>
      url === '/api/account/place' && (init.method || 'GET') === 'GET'
        ? reply(200, { language: null, region, server: { language: 'en-US', region: 'US' } })
        : base(url, init));
    let { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Language' }));
    await within(menu).findByRole('menuitemradio', { name: 'Deutsch' });
    fireEvent.keyDown(document.activeElement, { key: 'Escape' });
    region = 'FR'; // changed on My account meanwhile
    ({ menu } = await openAccount());
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Language' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/account/place' && (i?.method || 'GET') === 'GET')).toHaveLength(2));
    fireEvent.click(await within(menu).findByRole('menuitemradio', { name: 'Deutsch' }));
    await waitFor(() => {
      const put = fetchMock.mock.calls.find(([u, i]) => u === '/api/account/place' && i?.method === 'PUT');
      expect(JSON.parse(put[1].body)).toEqual({ language: 'de-DE', region: 'FR' });
    });
  });

  it('says so when the language can\'t be saved', async () => {
    const fetchMock = renderApp(admin, {
      'GET /api/account/place': { language: null, region: null, server: { language: 'en-US', region: 'US' } },
    });
    const base = fetchMock.getMockImplementation();
    fetchMock.mockImplementation((url, init = {}) =>
      init.method === 'PUT' ? reply(500, { detail: 'The database is busy.' }) : base(url, init));
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Language' }));
    fireEvent.click(await within(menu).findByRole('menuitemradio', { name: 'Deutsch' }));
    expect(await within(screen.getByTestId('toasts-failed')).findByText('The database is busy.')).toBeInTheDocument();
  });

  it('closes for good when the page changes some other way', async () => {
    renderApp();
    await openAccount();
    // The / key while the menu is open goes to Search.
    fireEvent.keyDown(screen.getByRole('button', { name: 'Account menu, 2 new alerts' }), { key: '/' });
    await screen.findByRole('textbox', { name: 'Search' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    // Back on the page it was opened on, it stays closed.
    fireEvent.click(screen.getAllByRole('link', { name: 'My requests' })[0]);
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Search' })).not.toBeInTheDocument());
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('offers no language when the profile\'s can\'t be read', async () => {
    const fetchMock = renderApp();
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Language' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(within(menu).queryByRole('menuitemradio')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
  });

  it('restarts after a confirm, then shows Restarting', async () => {
    const fetchMock = renderApp(admin, {
      'GET /api/auth/status': { setup_needed: false, user: admin, stop: 'restart' },
      'POST /api/system/restart': { stopping: 'restart', waiting_for: ['Daily backup'], boot: 'run1' },
    });
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Restart' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Restart Requestarr?' });
    // Drawn outside the top bar, whose blur would shrink it to the bar.
    expect(dialog.closest('header')).toBeNull();
    expect(within(dialog).getByText(/only if its container is set to restart/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restart' }));
    expect(await screen.findByRole('heading', { name: 'Restarting…' })).toBeInTheDocument();
    expect(screen.getByText('Letting this finish first: Daily backup.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/system/restart' && i?.method === 'POST')).toBe(true);
  });

  it('Cancel leaves it running', async () => {
    const fetchMock = renderApp(admin, { 'GET /api/auth/status': { setup_needed: false, user: admin, stop: 'restart' } });
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Restart' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/system/restart')).toBe(false);
    // Focus goes back to the picture.
    expect(screen.getByRole('button', { name: 'Account menu, 2 new alerts' })).toHaveFocus();
  });

  it('offers Shut down where it runs on its own', async () => {
    renderApp(admin, {
      'GET /api/auth/status': { setup_needed: false, user: admin, stop: 'shut_down' },
      'POST /api/system/shutdown': { stopping: 'shut_down', waiting_for: [] },
    });
    const { menu } = await openAccount();
    expect(within(menu).queryByRole('menuitem', { name: 'Restart' })).not.toBeInTheDocument();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Shut down' }));
    fireEvent.click(within(screen.getByRole('alertdialog', { name: 'Shut down Requestarr?' })).getByRole('button', { name: 'Shut down' }));
    expect(await screen.findByRole('heading', { name: 'Requestarr is shutting down' })).toBeInTheDocument();
  });
});

describe('keyboard shortcuts', () => {
  it('? shows the list, and Esc closes it', async () => {
    renderApp();
    await screen.findByRole('button', { name: 'Account menu, 2 new alerts' });
    fireEvent.keyDown(document.body, { key: '?' });
    const dialog = screen.getByRole('dialog', { name: 'Keyboard shortcuts' });
    expect(within(dialog).getByText('Go to Search')).toBeInTheDocument();
    fireEvent.keyDown(document.activeElement, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('/ goes to Search with the box ready', async () => {
    renderApp();
    await screen.findByRole('button', { name: 'Account menu, 2 new alerts' });
    fireEvent.keyDown(document.body, { key: '/' });
    const box = await screen.findByRole('textbox', { name: 'Search' });
    await waitFor(() => expect(box).toHaveFocus());
  });

  it('leaves Ctrl and Alt keys to the browser', async () => {
    renderApp();
    await screen.findByRole('button', { name: 'Account menu, 2 new alerts' });
    fireEvent.keyDown(document.body, { key: '?', ctrlKey: true });
    fireEvent.keyDown(document.body, { key: '/', altKey: true });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Search' })).not.toBeInTheDocument();
  });

  it('does nothing while a window is open', async () => {
    renderApp();
    fireEvent.click(await screen.findByRole('button', { name: 'Open menu' }));
    screen.getByRole('dialog', { name: 'Menu' });
    fireEvent.keyDown(document.body, { key: '?' });
    expect(screen.queryByRole('dialog', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument();
  });

  it('the account menu opens the same list, and closing it goes back to the picture', async () => {
    renderApp();
    const { menu } = await openAccount();
    fireEvent.click(within(menu).getByRole('menuitem', { name: /Keyboard shortcuts/ }));
    const dialog = screen.getByRole('dialog', { name: 'Keyboard shortcuts' });
    fireEvent.click(within(dialog).getAllByRole('button', { name: 'Close' })[0]);
    expect(screen.getByRole('button', { name: 'Account menu, 2 new alerts' })).toHaveFocus();
  });

  it('leaves the keys alone while typing in a box', async () => {
    renderApp();
    await screen.findByRole('button', { name: 'Account menu, 2 new alerts' });
    const box = document.createElement('input');
    document.body.appendChild(box);
    fireEvent.keyDown(box, { key: '?' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    box.remove();
  });
});

describe('restarting screen', () => {
  it('reloads once the server went away and came back', async () => {
    const reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {});
    const answers = ['run1', null, null, 'run2'];
    const fetchMock = vi.fn(() => {
      const run = answers.length ? answers.shift() : 'run2';
      return run ? reply(200, { user: admin, boot: run }) : Promise.reject(new Error('down'));
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<Stopping what="restart" waiting={[]} boot="run1" every={5} />);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    // Not on the first answer, while it was still the old run.
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/auth/status');
    reload.mockRestore();
  });

  it('a missed answer while it waits doesn\'t reload onto the old run', async () => {
    const reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {});
    const answers = ['run1', null, 'run1', 'run1', 'run1'];
    const fetchMock = vi.fn(() => {
      const run = answers.length ? answers.shift() : 'run1';
      return run ? reply(200, { user: admin, boot: run }) : Promise.reject(new Error('blip'));
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<Stopping what="restart" waiting={['Daily backup']} boot="run1" every={5} />);
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(5));
    expect(reload).not.toHaveBeenCalled();
    reload.mockRestore();
  });

  it('signed out after it came back, it still reloads once it went away', async () => {
    const reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {});
    const answers = ['run1', null, '?'];
    vi.stubGlobal('fetch', vi.fn(() => {
      const run = answers.length ? answers.shift() : '?';
      if (!run) return Promise.reject(new Error('down'));
      return reply(200, run === '?' ? { setup_needed: false, user: null } : { user: admin, boot: run });
    }));
    render(<Stopping what="restart" waiting={[]} boot="run1" every={5} />);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    reload.mockRestore();
  });

  it('reloads when a new run answers, even if it never saw it go away', async () => {
    const reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {});
    const fetchMock = vi.fn(() => reply(200, { user: admin, boot: 'run2' }));
    vi.stubGlobal('fetch', fetchMock);
    render(<Stopping what="restart" waiting={[]} boot="run1" every={5} />);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    reload.mockRestore();
  });

  it('says so when it takes long', async () => {
    const reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {});
    vi.stubGlobal('fetch', vi.fn(() => reply(200, { user: admin, boot: 'run1' })));
    render(<Stopping what="restart" waiting={[]} boot="run1" every={5} late={20} />);
    expect(await screen.findByText("Requestarr hasn't come back yet. Check it on the server.")).toBeInTheDocument();
    expect(screen.getByText(/only if its container is set to restart/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
    reload.mockRestore();
  });
});
