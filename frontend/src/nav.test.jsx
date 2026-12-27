import { describe, expect, it, vi, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within, cleanup } from '@testing-library/react';
import { useState } from 'react';
import { Link, MemoryRouter } from 'react-router';
import App from './App.jsx';
import NavDrawer, { useSidebarCollapsed } from './components/NavDrawer.jsx';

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

const admin = { id: 1, username: 'Boss', display_name: null, is_admin: true, must_change_password: false };

function reply(status, body) {
  return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
}

function renderApp(user = admin, routes = {}) {
  const all = {
    'GET /api/auth/status': { setup_needed: false, user },
    'GET /api/alerts/count': { unread: 2 },
    ...routes,
  };
  const fetchMock = vi.fn((url, init = {}) => {
    const body = all[`${init.method || 'GET'} ${url}`];
    return body === undefined ? reply(404, { detail: 'no mock' }) : reply(200, body);
  });
  vi.stubGlobal('fetch', fetchMock);
  render(
    <MemoryRouter initialEntries={['/requests']}>
      <App />
    </MemoryRouter>,
  );
  return fetchMock;
}

describe('app shell', () => {
  it('has a menu button that opens every page link, with the new-alert count', async () => {
    renderApp();
    const opener = await screen.findByRole('button', { name: 'Open menu' });
    expect(opener).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(opener);
    expect(opener).toHaveAttribute('aria-expanded', 'true');
    const menu = screen.getByRole('dialog', { name: 'Menu' });
    for (const name of ['Discover', 'Search', 'My requests', 'Approvals', 'Profiles', 'Settings', 'Logs', 'My account']) {
      expect(within(menu).getByRole('link', { name })).toBeInTheDocument();
    }
    await waitFor(() => expect(within(menu).getByLabelText('2 new')).toBeInTheDocument());
    expect(within(menu).getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
    fireEvent.click(within(menu).getByRole('link', { name: 'Search' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('keeps admin pages out of a user\'s menu', async () => {
    renderApp({ ...admin, is_admin: false });
    fireEvent.click(await screen.findByRole('button', { name: 'Open menu' }));
    const menu = screen.getByRole('dialog', { name: 'Menu' });
    expect(within(menu).getByRole('link', { name: 'My account' })).toBeInTheDocument();
    for (const name of ['Approvals', 'Profiles', 'Settings', 'Logs']) {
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
    expect(screen.getByRole('link', { name: 'Search' })).toHaveAttribute('title', 'Search');
    expect(screen.getByRole('button', { name: 'Sign out' })).toHaveAttribute('title', 'Sign out');
  });

  it('signs out from the sidebar', async () => {
    const fetchMock = renderApp(admin, { 'POST /api/auth/logout': {} });
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/auth/logout' && i?.method === 'POST')).toBe(true),
    );
  });
});
