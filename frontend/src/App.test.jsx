import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import App from './App.jsx';
import { api, ApiError } from './api.js';
import { describeLimit, toLimit } from './kinds.js';

const ALERT_SETTINGS = {
  public_url: null, smtp_provider: null, smtp_host: null, smtp_port: 587, smtp_security: 'starttls',
  smtp_username: null, smtp_from: null, smtp_from_name: null, smtp_password_set: false, email_ready: false,
  providers: [],
};

function reply(status, body) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

function mockFetch(routes) {
  const fn = vi.fn((url, init = {}) => {
    const key = `${init.method || 'GET'} ${url}`;
    const handler = routes[key];
    if (!handler) return reply(404, { detail: `no mock for ${key}` });
    return typeof handler === 'function' ? handler(init) : reply(200, handler);
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

const renderApp = (path = '/') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );

const NOT_CONNECTED = {
  radarr: { url: null, root_folder: null, quality_profile_id: null, minimum_availability: 'released', api_key_set: false, ready: false },
  sonarr: { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false },
};

const admin = { id: 1, username: 'Boss', display_name: null, is_admin: true, can_manage: true, must_change_password: false };

// DESIGN-RULES A4.1: never the browser's own pop-up. Every "are you sure"
// is the app's own window (components/Confirm.jsx).
it('has no browser pop-ups anywhere in the website', () => {
  const here = dirname(fileURLToPath(import.meta.url));
  const files = readdirSync(here, { recursive: true }).filter((f) => /\.jsx?$/.test(f) && !/\.test\./.test(f));
  // window.confirm(...), globalThis?.alert (...), window['prompt'](...), or
  // a bare confirm(...) that isn't part of a longer name. Comments don't count.
  const popUp = /(^|[^.\w])((window|globalThis|self|top|parent)\s*(\?\.|\.|\[\s*['"`]))?\s*(confirm|alert|prompt)\b\s*(['"`]\s*\])?\s*(\?\.)?\s*\(/m;
  const code = (f) => readFileSync(join(here, f), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  const found = files.filter((f) => popUp.test(code(f)));
  expect(files.length).toBeGreaterThan(50);
  expect(found).toEqual([]);
});

describe('App', () => {
  it('asks for the first admin when nothing is set up', async () => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: true, user: null } });
    renderApp();
    expect(await screen.findByText('Make your admin account')).toBeInTheDocument();
    expect(screen.queryByLabelText('Setup code')).not.toBeInTheDocument();
  });

  it('asks for the setup code from the log away from home', async () => {
    let done = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': () =>
        reply(200, done ? { setup_needed: false, user: admin } : { setup_needed: true, user: null, setup_code_needed: true }),
      'POST /api/auth/setup': (init) => {
        if (JSON.parse(init.body).setup_code !== 'K7QM-2XPA-9RTD') {
          return reply(403, { detail: "That setup code isn't right. Use the newest one in the log." });
        }
        done = true;
        return reply(200, { setup_needed: false, user: admin });
      },
    });
    renderApp();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('User name'), 'Boss');
    await user.type(screen.getByLabelText('Password'), 'correct horse battery');
    await user.type(screen.getByLabelText('Same password again'), 'correct horse battery');
    const make = screen.getByRole('button', { name: 'Make admin account' });
    expect(make).toBeDisabled();
    await user.type(screen.getByLabelText('Setup code'), 'AAAA-BBBB-CCCC');
    await user.click(make);
    expect(await screen.findByRole('alert')).toHaveTextContent("That setup code isn't right.");
    await user.clear(screen.getByLabelText('Setup code'));
    await user.type(screen.getByLabelText('Setup code'), 'K7QM-2XPA-9RTD');
    await user.click(make);
    await waitFor(() => expect(screen.queryByText('Make your admin account')).not.toBeInTheDocument());
    const sent = fetchMock.mock.calls.filter(([u, i]) => u === '/api/auth/setup' && i.method === 'POST');
    expect(JSON.parse(sent.at(-1)[1].body)).toEqual({
      username: 'Boss', password: 'correct horse battery', setup_code: 'K7QM-2XPA-9RTD',
    });
  });

  it('shows the setup code box when the server turns setup down', async () => {
    mockFetch({
      'GET /api/auth/status': { setup_needed: true, user: null, setup_code_needed: false },
      'POST /api/auth/setup': () =>
        reply(403, { detail: "Requestarr can't tell that you're on your home network. Enter the setup code from its log." }),
    });
    renderApp();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('User name'), 'Boss');
    await user.type(screen.getByLabelText('Password'), 'correct horse battery');
    await user.type(screen.getByLabelText('Same password again'), 'correct horse battery');
    await user.click(screen.getByRole('button', { name: 'Make admin account' }));
    expect(await screen.findByLabelText('Setup code')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Enter the setup code from its log.');
  });

  it('shows the sign-in form and signs in', async () => {
    let signedIn = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': () => reply(200, { setup_needed: false, user: signedIn ? admin : null }),
      'POST /api/auth/login': () => {
        signedIn = true;
        return reply(200, { user: admin });
      },
    });
    renderApp();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('User name'), 'Boss');
    await user.type(screen.getByLabelText('Password'), 'correct horse');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('tablist', { name: 'What to discover' })).toBeInTheDocument();
    const login = fetchMock.mock.calls.find(([u, i]) => u === '/api/auth/login' && i.method === 'POST');
    expect(JSON.parse(login[1].body)).toEqual({ username: 'Boss', password: 'correct horse' });
    expect(screen.getByText('Users')).toBeInTheDocument();
  });

  it('shows the wrong-password message', async () => {
    mockFetch({
      'GET /api/auth/status': { setup_needed: false, user: null },
      'POST /api/auth/login': () => reply(401, { detail: 'Wrong user name or password.' }),
    });
    renderApp();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('User name'), 'Boss');
    await user.type(screen.getByLabelText('Password'), 'nope nope');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong user name or password.');
  });

  it('makes a new profile choose its own password first', async () => {
    mockFetch({
      'GET /api/auth/status': {
        setup_needed: false,
        user: { ...admin, is_admin: false, username: 'kid', must_change_password: true },
      },
    });
    renderApp();
    expect(await screen.findByText('Choose your own password')).toBeInTheDocument();
    expect(screen.queryByText('Users')).not.toBeInTheDocument();
  });

  it('hides admin pages from users', async () => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: { ...admin, is_admin: false } } });
    renderApp();
    await waitFor(() => expect(screen.getAllByRole('link', { name: 'Discover' }).length).toBeGreaterThan(0));
    expect(screen.queryByText('Users')).not.toBeInTheDocument();
    expect(screen.queryByText('Logs')).not.toBeInTheDocument();
    expect(screen.queryByText('Settings')).not.toBeInTheDocument();
  });

  // DESIGN-RULES A3.7: an admin page says who can open it, with the way home,
  // rather than quietly showing Discover; an address with no page says so.
  it.each([
    ['/system/events', 'Only admins can open System'],
    ['/logs', 'Only admins can open System'],
    ['/settings/email', 'Only admins and roles that change settings can open Settings'],
    ['/users', 'Only admins and roles that manage users can open Users'],
    ['/approvals', 'Only admins and roles that approve requests can open Approvals'],
    ['/free-up', 'Only admins can free up space'],
    ['/no-such-page', "There's no page here"],
    ['/movie/not-a-number', "There's no page here"],
  ])('says %s is not for this profile', async (path, title) => {
    const plain = { ...admin, is_admin: false, can_manage: false };
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: plain } });
    renderApp(path);
    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument();
    const body = title === "There's no page here" ? 'The address may be old or mistyped.' : 'If you need access, ask an admin.';
    expect(screen.getByText(body)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go home' })).toHaveAttribute('href', '/');
  });

  // An admin's unknown Settings or System section is "no page here", under
  // the page's own tabs, with the phone's drop-down naming no section; the
  // bare addresses still open the first section.
  it.each([
    ['/settings/nope', 'Settings section'],
    ['/system/nope', 'System section'],
  ])('says %s has no page, for an admin too', async (path, pick) => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: admin }, 'GET /api/alerts/count': { unread: 0 } });
    renderApp(path);
    expect(await screen.findByRole('heading', { name: "There's no page here" })).toBeInTheDocument();
    expect(screen.getByLabelText(pick)).toHaveValue('');
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
  });

  // People moving from Overseerr or Jellyseerr may have old bookmarks.
  it.each([['/movie/603', '/api/title/movie/603'], ['/tv/1396', '/api/title/tv/1396']])(
    'opens the old address %s as the same title', async (path, asked) => {
      const fetchMock = mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: admin } });
      renderApp(path);
      await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u.startsWith(asked))).toBe(true));
    },
  );

  it('opens /system at its first section', async () => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: admin }, 'GET /api/alerts/count': { unread: 0 } });
    renderApp('/system');
    await waitFor(() => expect(screen.getByLabelText('System section')).toHaveValue('status'));
  });

  // DESIGN-RULES B3.1: Settings opens a list of its pages, each with a line.
  it.each(['/settings', '/settings/'])('opens %s at the list of Settings pages', async (path) => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: admin }, 'GET /api/alerts/count': { unread: 0 } });
    renderApp(path);
    const pages = await screen.findByRole('navigation', { name: 'Settings pages' });
    const links = within(pages).getAllByRole('link');
    expect(links.map((a) => a.getAttribute('href'))).toEqual([
      '/settings/requests', '/settings/connections', '/settings/email', '/settings/webhooks',
      '/settings/sign-in', '/settings/roles', '/settings/apps', '/settings/ombi', '/settings/seerr',
    ]);
    expect(within(links[0]).getByText('How many requests each person gets, and how requests are followed.')).toBeInTheDocument();
    // The list is the way in, so the section picker waits for a page.
    expect(screen.queryByLabelText('Settings section')).not.toBeInTheDocument();
  });

  // A page that fits the screen mustn't scroll: full-height parts use the
  // visible height (dvh, not vh, which on phones counts the browser's bars
  // as hidden) and there's no big empty band under the page.
  it('sizes the page to the visible screen with no extra room at the bottom', async () => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: { ...admin, is_admin: false } } });
    const { container } = renderApp('/problems');
    const main = await screen.findByRole('main');
    expect(container.firstElementChild).toHaveClass('min-h-dvh');
    expect(screen.getByRole('complementary')).toHaveClass('h-dvh');
    expect(main.className).not.toMatch(/\bpb-(1[0-9]|[2-9][0-9])\b/);
    expect(main).toHaveClass('pt-6', 'pb-[max(1.5rem,env(safe-area-inset-bottom))]');
    expect(container.innerHTML).not.toMatch(/\b(min-h|h)-screen\b/);
  });

  it('shows how many requests are left on My account', async () => {
    mockFetch({
      'GET /api/auth/status': { setup_needed: false, user: { ...admin, is_admin: false } },
      'GET /api/requests/limits': [
        { kind: 'movie', limit: 10, used: 3, remaining: 7, days: 7, next_free_at: null },
        { kind: 'tv', limit: null, used: 0, remaining: null, days: 7, next_free_at: null },
        { kind: 'book', limit: 0, used: 0, remaining: 0, days: 7, next_free_at: null },
        { kind: 'game', limit: 2, used: 2, remaining: 0, days: 7, next_free_at: null },
      ],
    });
    renderApp('/account');
    expect(await screen.findByText('My request limits')).toBeInTheDocument();
    expect(screen.getByText('7 of 10 left (every 7 days)')).toBeInTheDocument();
    expect(screen.getByText('No limit')).toBeInTheDocument();
    expect(screen.getByText("Your account can't request these")).toBeInTheDocument();
    expect(screen.getByText('0 of 2 left (every 7 days)')).toBeInTheDocument();
  });

  it('saves the server request limits', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { setup_needed: false, user: admin },
      'GET /api/settings/limits': { days: 7, defaults: { movie: 10, tv: null, book: null, game: null }, better_per_day: 3 },
      'GET /api/settings/services': NOT_CONNECTED,
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'PUT /api/settings/limits': (init) => reply(200, JSON.parse(init.body)),
    });
    renderApp('/settings/requests');
    const user = userEvent.setup();
    const movies = await screen.findByLabelText('Movies limit');
    expect(movies).toHaveValue('10');
    await user.clear(movies);
    await user.type(screen.getByLabelText('Games limit'), '2');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    const put = fetchMock.mock.calls.find(([u, i]) => u === '/api/settings/limits' && i.method === 'PUT');
    expect(JSON.parse(put[1].body)).toEqual({
      days: 7,
      defaults: { movie: null, tv: null, book: null, game: 2, comic: null, music: null, manga: null, magazine: null, podcast: null, youtube: null, subtitles: null },
      better_per_day: 3,
    });
  });

  it('refuses a limit that is not a whole number', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { setup_needed: false, user: admin },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/services': NOT_CONNECTED,
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
    });
    renderApp('/settings/requests');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Books limit'), '2.5');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('whole numbers');
    expect(fetchMock.mock.calls.some(([, i]) => i && i.method === 'PUT')).toBe(false);
  });
});

describe('limits', () => {
  it('reads blank as no number and refuses fractions', () => {
    expect(toLimit('')).toBeNull();
    expect(toLimit(' 4 ')).toBe(4);
    expect(toLimit('0')).toBe(0);
    expect(Number.isNaN(toLimit('-1'))).toBe(true);
    expect(Number.isNaN(toLimit('1.5'))).toBe(true);
  });

  it('says when the next request frees up', () => {
    const text = describeLimit({ limit: 1, remaining: 0, days: 1, next_free_at: '2026-12-14T18:00:00+00:00' });
    expect(text).toMatch(/^0 of 1 left \(every day\) · next one /);
  });
});

describe('api', () => {
  it('turns server errors into readable messages', async () => {
    mockFetch({ 'GET /api/x': () => reply(403, { detail: 'Only admins can do that.' }) });
    await expect(api('/x')).rejects.toEqual(new ApiError(403, 'Only admins can do that.'));
    mockFetch({ 'GET /api/y': () => reply(422, { detail: [{ msg: 'bad' }] }) });
    await expect(api('/y')).rejects.toThrow('Please check what you typed.');
  });
});
