import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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

const admin = { id: 1, username: 'Boss', display_name: null, is_admin: true, must_change_password: false };

describe('App', () => {
  it('asks for the first admin when nothing is set up', async () => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: true, user: null } });
    renderApp();
    expect(await screen.findByText('Make your admin profile')).toBeInTheDocument();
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
    const make = screen.getByRole('button', { name: 'Make admin profile' });
    expect(make).toBeDisabled();
    await user.type(screen.getByLabelText('Setup code'), 'AAAA-BBBB-CCCC');
    await user.click(make);
    expect(await screen.findByRole('alert')).toHaveTextContent("That setup code isn't right.");
    await user.clear(screen.getByLabelText('Setup code'));
    await user.type(screen.getByLabelText('Setup code'), 'K7QM-2XPA-9RTD');
    await user.click(make);
    await waitFor(() => expect(screen.queryByText('Make your admin profile')).not.toBeInTheDocument());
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
    await user.click(screen.getByRole('button', { name: 'Make admin profile' }));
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
    expect(screen.getByText('Profiles')).toBeInTheDocument();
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
    expect(screen.queryByText('Profiles')).not.toBeInTheDocument();
  });

  it('hides admin pages from users', async () => {
    mockFetch({ 'GET /api/auth/status': { setup_needed: false, user: { ...admin, is_admin: false } } });
    renderApp();
    await waitFor(() => expect(screen.getByText('My account')).toBeInTheDocument());
    expect(screen.queryByText('Profiles')).not.toBeInTheDocument();
    expect(screen.queryByText('Logs')).not.toBeInTheDocument();
    expect(screen.queryByText('Settings')).not.toBeInTheDocument();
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
    expect(screen.getByText("Your profile can't request these")).toBeInTheDocument();
    expect(screen.getByText('0 of 2 left (every 7 days)')).toBeInTheDocument();
  });

  it('saves the server request limits', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { setup_needed: false, user: admin },
      'GET /api/settings/limits': { days: 7, defaults: { movie: 10, tv: null, book: null, game: null } },
      'GET /api/settings/services': NOT_CONNECTED,
      'GET /api/settings/tmdb': { key_set: false },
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
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    const put = fetchMock.mock.calls.find(([u, i]) => u === '/api/settings/limits' && i.method === 'PUT');
    expect(JSON.parse(put[1].body)).toEqual({ days: 7, defaults: { movie: null, tv: null, book: null, game: 2, comic: null } });
  });

  it('refuses a limit that is not a whole number', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { setup_needed: false, user: admin },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/services': NOT_CONNECTED,
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
    });
    renderApp('/settings/requests');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Books limit'), '2.5');
    await user.click(screen.getByRole('button', { name: 'Save' }));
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
