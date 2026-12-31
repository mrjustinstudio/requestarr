import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, RouterProvider, createMemoryRouter } from 'react-router';
import App from './App.jsx';
import { checkedWhen, lookingLines } from './looking.js';
import { emptyBefore, whenWords } from './recent.js';
import { inSeries, missing, placeLine, standLine, tooMany, unitsOf } from './series.js';
import { unlistedLines, webLink } from './unlisted.js';
import { sessionCache } from './liveSearch.js';
import Toasts from './components/Toasts.jsx';
import { useToast } from './toasts.js';
import { Crashed } from './components/PageStates.jsx';

// Search keeps answers for the session; every test starts without them.
beforeEach(() => sessionCache.clear());

// Search now for what's in the box: Enter, without waiting for typing to pause.
async function searchNow(user) {
  await user.click(screen.getByLabelText('Search'));
  await user.keyboard('{Enter}');
}

const PROVIDERS = [
  {
    id: 'gmail', name: 'Gmail', host: 'smtp.gmail.com', port: 587, security: 'starttls', username: 'address',
    password: 'App password', help: 'Turn on 2-Step Verification, then make an app password.',
    link: 'https://support.google.com/accounts/answer/185833',
  },
  {
    id: 'outlook', name: 'Outlook.com or Hotmail', works: false,
    help: "Outlook.com can't send Requestarr's alerts. Pick another provider.", link: 'https://support.microsoft.com/x',
  },
  {
    id: 'brevo', name: 'Brevo (sending service)', host: 'smtp-relay.brevo.com', port: 465, security: 'ssl',
    username: null, password: 'SMTP key', help: 'Copy the login shown on the SMTP tab.',
    link: 'https://developers.brevo.com/docs/smtp-integration',
  },
  {
    id: 'other', name: 'Other mail server', host: null, port: null, security: null, username: null,
    password: 'Password', help: 'Type the server your provider gives.', link: null,
  },
];

const ALERT_SETTINGS = {
  public_url: null, smtp_provider: null, smtp_host: null, smtp_port: 587, smtp_security: 'starttls',
  smtp_username: null, smtp_from: null, smtp_from_name: null, smtp_password_set: false, email_ready: false,
  providers: PROVIDERS,
};

// A title page's "…" menu (design rule C2.5): open it, pick an item.
async function fromMenu(user, title, name) {
  await user.click(await screen.findByRole('button', { name: `More for ${title}` }));
  await user.click(screen.getByRole('menuitem', { name }));
}

function reply(status, body) {
  return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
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

const bodyOf = (fetchMock, method, url) => {
  const call = fetchMock.mock.calls.find(([u, i]) => u === url && i && i.method === method);
  return call ? JSON.parse(call[1].body) : undefined;
};

const renderAt = (path) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );

const kid = { id: 2, username: 'kid', display_name: null, is_admin: false, must_change_password: false };
const boss = { id: 1, username: 'Boss', display_name: null, is_admin: true, can_manage: true, must_change_password: false };
// GET /api/roles: the two starting roles and one more.
const NO_LIMITS = { movie: null, tv: null, book: null, game: null, comic: null };
const ALL_KINDS = ['movie', 'tv', 'book', 'game', 'comic'];
const roleOf = (extra) => ({
  starter: false, key: null, kinds: ALL_KINDS, auto_kinds: [], limits: NO_LIMITS, approve: false, see_others: false,
  report: true, better: true, free: true, along: true, problems: false, users: false, settings: false, profiles: 0,
  ...extra,
});
const ROLES_REPLY = {
  roles: [
    roleOf({ id: 1, key: 'manager', name: 'Request manager', starter: true, approve: true, see_others: true }),
    roleOf({ id: 2, key: 'user', name: 'User', starter: true, profiles: 1 }),
    roleOf({ id: 3, name: 'Kids', kinds: ['movie'], report: false }),
  ],
  kinds: ['movie', 'tv', 'book'],
};
const status = (user) => ({ setup_needed: false, user });
// My requests' first page, unfiltered, as the server sends it.
const MINE = 'GET /api/requests/mine?show=all&sort=new';
const minePage = (rows, extra = {}) => ({
  requests: rows, total: rows.length, all: rows.length, kinds: [...new Set(rows.map((r) => r.kind))], ...extra,
});

const matrix = { kind: 'movie', title: 'The Matrix', year: 1999, tmdb_id: 603, poster: null, overview: 'Hacker.', state: 'none' };
const owned = { ...matrix, title: 'The Matrix Reloaded', tmdb_id: 604, state: 'available' };

// An answer the test hands over when it likes.
function later(body) {
  let give;
  const answer = new Promise((done) => { give = () => done(reply(200, body)); });
  return { answer: () => answer, give: () => act(async () => { give(); await answer; }) };
}

describe('Search', () => {
  it('shows at once that it is searching, and says so when it takes long', async () => {
    const slow = later([matrix]);
    mockFetch({ 'GET /api/auth/status': status(kid), 'GET /api/search?kind=movie&q=matrix&keep=false': slow.answer });
    renderAt('/search');
    fireEvent.click(await screen.findByRole('button', { name: 'Movies' }));
    const box = screen.getByLabelText('Search');
    vi.useFakeTimers();
    try {
      // As soon as there are words, before typing has paused.
      fireEvent.change(box, { target: { value: 'matrix' } });
      // The button, the grey cards and the words a screen reader hears.
      const button = screen.getByRole('button', { name: 'Searching…' });
      expect(button).toHaveAttribute('aria-disabled', 'true');
      expect(button.querySelector('svg')).toHaveClass('motion-safe:animate-spin');
      expect(screen.getByText('Searching for “matrix”…')).toBeInTheDocument();
      const cards = screen.getByTestId('searching');
      expect(cards).toHaveClass('motion-safe:animate-pulse');
      expect(cards.children).toHaveLength(6);
      expect(cards).toHaveAttribute('aria-hidden', 'true');

      act(() => { vi.advanceTimersByTime(7900); });
      expect(screen.queryByText(/Still looking/)).toBeNull();
      act(() => { vi.advanceTimersByTime(200); });
      expect(screen.getByText('Still looking. Some searches take a little longer.')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
    await slow.give();
    expect(await screen.findByText('The Matrix')).toBeInTheDocument();
    expect(screen.queryByTestId('searching')).toBeNull();
    expect(screen.queryByText(/Still looking/)).toBeNull();
    expect(screen.getByText('1 result')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Search' })).toBeEnabled();
  });

  it('clears the old answer as the words change, names the search, and keeps answers', async () => {
    const answers = [later([]), later([])];
    let n = 0;
    const next = () => answers[n++].answer();
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=The%20Clockwork%20Orchard': next,
      'GET /api/search?kind=movie&q=Harbor%20of%20Glass': next,
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    const box = screen.getByLabelText('Search');
    await user.type(box, 'The Clockwork Orchard{Enter}');
    expect(screen.getByText('Searching for “The Clockwork Orchard”…')).toBeInTheDocument();
    await answers[0].give();
    expect(await screen.findByText('Nothing found for “The Clockwork Orchard”')).toBeInTheDocument();
    // Other words: the old answer is gone as soon as they're typed.
    await user.clear(box);
    await user.type(box, 'Harbor of Glass');
    expect(screen.queryByText(/Nothing found/)).toBeNull();
    await searchNow(user);
    expect(screen.queryByText(/Nothing found/)).toBeNull();
    expect(screen.getByText('Searching for “Harbor of Glass”…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeInTheDocument();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await answers[1].give();
    expect(await screen.findByText('Nothing found for “Harbor of Glass”')).toBeInTheDocument();
    // The same words again: the answer is kept, the server isn't asked twice.
    await searchNow(user);
    expect(screen.getByText('Nothing found for “Harbor of Glass”')).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([u]) => u.startsWith('/api/search?kind=movie&q=Harbor'))).toHaveLength(1);
  });

  it('shows that it searched even when the answer is instant', async () => {
    mockFetch({ 'GET /api/auth/status': status(kid), 'GET /api/search?kind=movie&q=matrix&keep=false': [matrix] });
    renderAt('/search');
    fireEvent.click(await screen.findByRole('button', { name: 'Movies' }));
    vi.useFakeTimers();
    try {
      fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'matrix' } });
      // Typing pauses; the search starts and is answered at once.
      await act(() => vi.advanceTimersByTimeAsync(300));
      await act(() => vi.advanceTimersByTimeAsync(350));
      expect(screen.getByTestId('searching')).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(100));
      expect(screen.queryByTestId('searching')).toBeNull();
      expect(screen.getByText('The Matrix')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("never lets an older search's answer replace a newer one's", async () => {
    const first = later([{ ...matrix, title: 'Old answer' }]);
    const second = later([matrix]);
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=mat': first.answer,
      'GET /api/search?kind=movie&q=matrix': second.answer,
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    const box = screen.getByLabelText('Search');
    await user.type(box, 'mat{Enter}');
    // Other words can be searched for without waiting.
    await user.type(box, 'rix{Enter}');
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeInTheDocument();
    await first.give();
    expect(screen.queryByText('Old answer')).toBeNull();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await second.give();
    expect(await screen.findByText('The Matrix')).toBeInTheDocument();
    expect(screen.queryByText('Old answer')).toBeNull();
  });

  it('finds movies and requests one', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=matrix': [matrix, owned],
      // Read again after asking, without counting as another search.
      'GET /api/search?kind=movie&q=matrix&keep=false': [{ ...matrix, state: 'requested' }, owned],
      'POST /api/requests': () => reply(201, { id: 9, title: 'The Matrix', status: 'pending' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    await user.type(screen.getByLabelText('Search'), 'matrix');
    await searchNow(user);
    expect(await screen.findByText('The Matrix')).toBeInTheDocument();
    expect(screen.getByText('On the server')).toBeInTheDocument();
    // Only the movie that isn't there gets a Request button.
    const buttons = screen.getAllByRole('button', { name: 'Request' });
    expect(buttons).toHaveLength(1);
    await user.click(buttons[0]);
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 603 });
    expect(await screen.findByText('Requested')).toBeInTheDocument();
  });

  describe('recent searches', () => {
    const ago = (hours) => new Date(Date.now() - hours * 3600000).toISOString();
    const rows = [
      { id: 5, kind: 'book', words: 'hyperion', platform: null, platform_name: null, found: 0, at: ago(0.2) },
      { id: 4, kind: 'game', words: 'mario', platform: 'n64', platform_name: 'Nintendo 64', found: 3, at: ago(24 * 30) },
    ];

    it('shows them under an empty box, and a press runs one again', async () => {
      const slow = later([]);
      const fetchMock = mockFetch({
        'GET /api/auth/status': status(kid),
        'GET /api/searches': rows,
        'GET /api/search/platforms': [{ slug: 'n64', name: 'Nintendo 64' }],
        'GET /api/search?kind=game&q=mario&platform=n64': slow.answer,
      });
      renderAt('/search');
      const user = userEvent.setup();
      const list = await screen.findByRole('region', { name: 'Recent searches' });
      expect(within(list).getByText('Books · Nothing found, 12 minutes ago')).toBeInTheDocument();
      const mario = within(list).getByRole('button', { name: /^mario/ });
      expect(mario).toHaveTextContent(/Games · Nintendo 64 · 3 found, [A-Z][a-z]{2} \d/);
      // Typing puts them away; emptying the box brings them back.
      await user.type(screen.getByLabelText('Search'), 'x');
      expect(screen.queryByRole('region', { name: 'Recent searches' })).toBeNull();
      await user.clear(screen.getByLabelText('Search'));
      await user.click(within(screen.getByRole('region', { name: 'Recent searches' })).getByRole('button', { name: /^mario/ }));
      expect(screen.getByLabelText('Search')).toHaveValue('mario');
      expect(screen.getByRole('button', { name: 'Games' })).toHaveAttribute('aria-pressed', 'true');
      expect(screen.getByTestId('searching')).toBeInTheDocument();
      await slow.give();
      expect(await screen.findByText('Nothing found for “mario”')).toBeInTheDocument();
      expect(screen.getByLabelText('Platform')).toHaveValue('n64');
      // One kind: the server keeps it in recent searches itself.
      expect(fetchMock.mock.calls.some(([u]) => u === '/api/search?kind=game&q=mario&platform=n64')).toBe(true);
    });

    it('removes one, or all of them', async () => {
      const fetchMock = mockFetch({
        'GET /api/auth/status': status(kid), 'GET /api/searches': rows,
        'DELETE /api/searches/5': () => reply(204), 'DELETE /api/searches': () => reply(204),
      });
      renderAt('/search');
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: 'Remove hyperion from recent searches' }));
      expect(screen.queryByText('hyperion')).toBeNull();
      expect(screen.getByText('mario')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'Clear all' }));
      expect(screen.queryByRole('region', { name: 'Recent searches' })).toBeNull();
      expect(fetchMock.mock.calls.filter(([, i]) => i?.method === 'DELETE').map(([u]) => u)).toEqual(['/api/searches/5', '/api/searches']);
    });

    it('says when the same search found nothing in the last day, and still runs it', async () => {
      const slow = later([]);
      mockFetch({
        'GET /api/auth/status': status(kid), 'GET /api/searches': rows,
        'GET /api/search?kind=book&q=Hyperion&keep=false': slow.answer, 'GET /api/search?kind=movie&q=Hyperion': [matrix],
      });
      renderAt('/search');
      const user = userEvent.setup();
      await screen.findByText('hyperion');
      await user.click(screen.getByRole('button', { name: 'Movies' }));
      await user.type(screen.getByLabelText('Search'), 'Hyperion');
      await searchNow(user); // movies: never looked for
      expect(await screen.findByText('The Matrix')).toBeInTheDocument();
      expect(screen.queryByText(/You searched for this/)).toBeNull();
      // Books only now: searched at once, without pressing Search.
      await user.click(screen.getByRole('button', { name: 'Movies' }));
      await user.click(screen.getByRole('button', { name: 'Books' }));
      expect(screen.getByText('You searched for this 12 minutes ago and nothing was found.')).toBeInTheDocument();
      await slow.give();
      expect(await screen.findByText('Nothing found for “Hyperion”')).toBeInTheDocument();
    });

    it("says nothing about them when the server doesn't have them yet", async () => {
      mockFetch({ 'GET /api/auth/status': status(kid) });
      renderAt('/search');
      await screen.findByLabelText('Search');
      expect(screen.queryByText('Recent searches')).toBeNull();
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('says when, in plain words', () => {
      const now = new Date(2026, 11, 16, 9, 30);
      const at = (...d) => whenWords(new Date(...d).toISOString(), now);
      expect(at(2026, 11, 16, 9, 29, 30)).toBe('just now');
      expect(at(2026, 11, 16, 9, 29)).toBe('1 minute ago');
      expect(at(2026, 11, 16, 7, 0)).toBe('earlier today');
      expect(at(2026, 11, 15, 23, 0)).toBe('yesterday');
      expect(at(2026, 11, 13, 9, 0)).toBe('3 days ago');
      expect(at(2026, 10, 28, 9, 0)).toBe('Nov 28');
      const empty = (...d) => [{ kind: 'game', words: 'mario', platform: null, found: 0, at: new Date(...d).toISOString() }];
      const mario = { kind: 'game', words: ' MARIO ', platform: 'n64' };
      expect(emptyBefore(empty(2026, 11, 15, 10, 0), mario, now)).toBe('You searched for this yesterday and nothing was found.');
      expect(emptyBefore(empty(2026, 11, 15, 9, 0), mario, now)).toBeNull(); // over a day ago
      expect(emptyBefore([{ ...empty(2026, 11, 16, 9, 0)[0], platform: 'snes' }], mario, now)).toBeNull();
    });
  });

  it('requests only the seasons that are missing', async () => {
    const show = {
      kind: 'tv', title: 'Breaking Bad', year: 2008, tvdb_id: 81189, poster: null, state: 'none',
      seasons: [
        { number: 1, state: 'available' },
        { number: 2, state: 'none' },
        { number: 3, state: 'none' },
      ],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=tv&q=breaking': [show],
      'POST /api/requests': () => reply(201, { id: 3, title: 'Breaking Bad', status: 'approved' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'TV' }));
    await user.type(screen.getByLabelText('Search'), 'breaking');
    await searchNow(user);
    expect(await screen.findByLabelText('Season 1')).toBeDisabled();
    await user.click(screen.getByLabelText('Season 3'));
    await user.click(screen.getByRole('button', { name: 'Request season' }));
    expect(await screen.findByRole('status')).toHaveTextContent('on its way');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'tv', tvdb_id: 81189, seasons: [2] });
  });

  it('shows why searching is not possible yet', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=up': () =>
        reply(503, { detail: "Movies can't be requested yet: an admin connects Radarr on the Settings page." }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    await user.type(screen.getByLabelText('Search'), 'up');
    await searchNow(user);
    expect(await screen.findByRole('alert')).toHaveTextContent('connects Radarr');
  });

  it('requests a book as ebook and audiobook', async () => {
    const book = {
      kind: 'book', title: 'Hyperion', author: 'Dan Simmons', year: 1989, provider: 'google_books',
      foreign_id: 'gb-1', poster: null, overview: '', state: 'none',
      formats: [{ format: 'ebook', state: 'none' }, { format: 'audiobook', state: 'none' }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=book&q=hyperion': [book],
      'POST /api/requests': () => reply(201, { id: 4, title: 'Hyperion', status: 'pending' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    await user.type(screen.getByLabelText('Search'), 'hyperion');
    await searchNow(user);
    expect(await screen.findByText(/^by Dan Simmons/)).toBeInTheDocument();
    // Both is picked to start with, and the bar shows both icons.
    expect(screen.getByRole('radio', { name: 'Both of Hyperion' })).toBeChecked();
    expect(screen.getByRole('button', { name: 'Request Hyperion' })).toHaveTextContent(/^Request both$/);
    expect(screen.getByRole('img', { name: 'Ebook and audiobook' })).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Audiobook of Hyperion' }));
    expect(screen.getByRole('img', { name: 'Audiobook' })).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Both of Hyperion' }));
    await user.click(screen.getByRole('button', { name: 'Request Hyperion' }));
    expect(await screen.findByRole('status')).toHaveTextContent('waits for approval');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'book', provider: 'google_books', foreign_id: 'gb-1', formats: ['ebook', 'audiobook'],
    });
  });

  it('can pick one format, and previews a book from its i', async () => {
    const book = {
      kind: 'book', title: 'Hyperion', author: 'Dan Simmons', authors: ['Dan Simmons'], year: 1989,
      series: 'Hyperion Cantos', series_position: 1, provider: 'hardcover', foreign_id: 'hc-9', poster: null,
      overview: 'Short blurb.', state: 'none',
      formats: [{ format: 'ebook', state: 'none' }, { format: 'audiobook', state: 'none' }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=book&q=hyperion': [book],
      'GET /api/book/hardcover/hc-9': { ...book, overview: 'The whole long story of the pilgrims.', pages: 482 },
      'POST /api/requests': () => reply(201, { id: 5, title: 'Hyperion', status: 'pending' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    await user.type(screen.getByLabelText('Search'), 'hyperion');
    await searchNow(user);
    expect(await screen.findByText('1989 · Book 1 of Hyperion Cantos')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Dan Simmons' })).toHaveAttribute('href', '/author?name=Dan%20Simmons');
    await user.click(screen.getByRole('radio', { name: 'Ebook of Hyperion' }));
    expect(screen.getByRole('button', { name: 'Request Hyperion' })).toHaveTextContent(/^Request ebook$/);

    // The i opens the preview, filled in from the book's page.
    const about = screen.getByRole('button', { name: 'About Hyperion' });
    await user.click(about);
    const sheet = await screen.findByRole('dialog', { name: 'About Hyperion' });
    expect(await within(sheet).findByText('The whole long story of the pilgrims.')).toBeInTheDocument();
    expect(within(sheet).getByText('1989 · 482 pages')).toBeInTheDocument();
    expect(within(sheet).getByText('Book 1 of Hyperion Cantos')).toBeInTheDocument();
    expect(within(sheet).getByRole('radio', { name: 'Both of Hyperion' })).toBeChecked();
    expect(within(sheet).getByRole('link', { name: "Open the book's page" })).toHaveAttribute('href', '/book/hardcover/hc-9');
    // Esc closes it and the i has focus again.
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(about).toHaveFocus();

    // Asking from the preview closes it.
    await user.click(about);
    const again = await screen.findByRole('dialog', { name: 'About Hyperion' });
    await user.click(within(again).getByRole('radio', { name: 'Audiobook of Hyperion' }));
    await user.click(within(again).getByRole('button', { name: 'Request Hyperion' }));
    expect(await screen.findByRole('status')).toHaveTextContent('waits for approval');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'book', provider: 'hardcover', foreign_id: 'hc-9', formats: ['audiobook'],
    });
  });

  it('only offers the book formats that are missing', async () => {
    const book = {
      kind: 'book', title: 'Hyperion', author: null, year: null, provider: 'google_books', foreign_id: 'gb-1',
      poster: null, overview: '', state: 'none',
      formats: [{ format: 'ebook', state: 'available' }, { format: 'audiobook', state: 'none' }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=book&q=hyperion': [book],
      'POST /api/requests': () => reply(201, { id: 4, title: 'Hyperion', status: 'approved' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    await user.type(screen.getByLabelText('Search'), 'hyperion');
    await searchNow(user);
    expect(await screen.findByRole('radio', { name: 'Ebook of Hyperion' })).toBeDisabled();
    expect(screen.getByRole('radio', { name: 'Both of Hyperion' })).toBeDisabled();
    expect(screen.getByRole('radio', { name: 'Audiobook of Hyperion' })).toBeChecked();
    expect(screen.getByText('Ebook on the server')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request Hyperion' }));
    expect(await screen.findByRole('status')).toHaveTextContent('on its way');
    expect(bodyOf(fetchMock, 'POST', '/api/requests').formats).toEqual(['audiobook']);
  });

  it('searches games on one platform and requests one', async () => {
    const game = {
      kind: 'game', title: 'Super Mario 64', year: 1996, provider: 'igdb', foreign_id: '1074',
      platform: 'n64', platform_name: 'Nintendo 64', poster: null, overview: '', state: 'none',
    };
    const owned = { ...game, title: 'Super Mario World', foreign_id: '1070', platform: 'snes', platform_name: 'Super Nintendo', state: 'available' };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search/platforms': [{ slug: 'n64', name: 'Nintendo 64' }, { slug: 'snes', name: 'Super Nintendo' }],
      'GET /api/search?kind=game&q=mario&platform=n64': [game, owned],
      'POST /api/requests': () => reply(201, { id: 8, title: 'Super Mario 64', status: 'pending' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Games' }));
    await user.selectOptions(await screen.findByLabelText('Platform'), 'n64');
    await user.type(screen.getByLabelText('Search'), 'mario');
    await searchNow(user);
    expect(await screen.findByText('Super Mario 64')).toBeInTheDocument();
    expect(screen.getByText('On the server')).toBeInTheDocument();
    expect(screen.getAllByRole('img', { name: 'Game' })).toHaveLength(2);
    const buttons = screen.getAllByRole('button', { name: 'Request' });
    expect(buttons).toHaveLength(1);
    await user.click(buttons[0]);
    expect(await screen.findByRole('status')).toHaveTextContent('Super Mario 64 is requested');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'game', provider: 'igdb', foreign_id: '1074', platform: 'n64',
    });
  });
});

describe('Request wording', () => {
  it('names books with their formats and games with their platform', async () => {
    const { what } = await import('./pages/Requests.jsx');
    expect(what({ kind: 'book', title: 'Hyperion', author: 'Dan Simmons', formats: ['ebook', 'audiobook'] }))
      .toBe('Hyperion by Dan Simmons (ebook and audiobook)');
    expect(what({ kind: 'game', title: 'Super Mario 64', platform: 'n64', platform_name: 'Nintendo 64' }))
      .toBe('Super Mario 64 (Nintendo 64)');
    expect(what({ kind: 'movie', title: 'Up', year: 2009 })).toBe('Up (2009)');
    expect(what({ kind: 'manga', title: 'Harbor Lights', note: 'Manga · 3 volumes' }))
      .toBe('Harbor Lights (Manga · 3 volumes)');
    // A podcast marked explicit says so in words.
    expect(what({ kind: 'podcast', title: 'Harbor Nights', note: 'Podcast · new episodes', explicit: true }))
      .toBe('Harbor Nights (Podcast · new episodes) · Explicit');
    expect(what({ kind: 'podcast', title: 'Harbor Talk', note: 'Podcast · new episodes', explicit: false }))
      .toBe('Harbor Talk (Podcast · new episodes)');
    expect(what({ kind: 'youtube', title: 'Harbor Talk', note: 'YouTube channel' })).toBe('Harbor Talk (YouTube channel)');
  });
});

const pendingReq = {
  id: 5, kind: 'movie', title: 'The Matrix', year: 1999, seasons: [], status: 'pending', user: 'kid',
  created_at: '2026-12-10T18:00:00+00:00', decline_reason: null, error: null,
};

describe('Requests', () => {
  beforeEach(() => window.localStorage.removeItem('requestarr.myRequests'));

  it('filters and sorts on the server, counts, pages and remembers the choice', async () => {
    const book = { ...pendingReq, id: 9, kind: 'book', title: 'Emma', author: 'Jane Austen', formats: ['ebook'] };
    const ready = { ...pendingReq, id: 8, title: 'Alien', year: 1979, status: 'available' };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([pendingReq, book], { total: 140, all: 140, kinds: ['movie', 'book'] }),
      'GET /api/requests/mine?show=all&sort=new&offset=2': minePage([ready], { total: 140, all: 140, kinds: ['movie', 'book'] }),
      'GET /api/requests/mine?show=ready&sort=new': minePage([ready], { total: 12, all: 140, kinds: ['movie', 'book'] }),
      'GET /api/requests/mine?show=ready&sort=title': minePage([ready], { total: 12, all: 140, kinds: ['movie', 'book'] }),
      'GET /api/requests/mine?show=ready&sort=title&kind=book': minePage([], { total: 0, all: 140, kinds: ['movie', 'book'] }),
      'GET /api/requests/mine?show=all&sort=title': minePage([ready], { total: 140, all: 140, kinds: ['movie', 'book'] }),
    });
    renderAt('/requests');
    const user = userEvent.setup();
    expect(await screen.findByText('The Matrix (1999)')).toBeInTheDocument();
    expect(screen.getByText('140 requests')).toBeInTheDocument();
    // Only the kinds this person has.
    expect([...screen.getByLabelText('Kind').options].map((o) => o.textContent)).toEqual(['All kinds', 'Movies', 'Books']);
    await user.click(screen.getByRole('button', { name: 'Show more (138 left)' }));
    expect(await screen.findByText('Alien (1979)')).toBeInTheDocument();
    expect(screen.getByText('The Matrix (1999)')).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Show'), 'ready');
    expect(await screen.findByText('12 of 140 requests')).toBeInTheDocument();
    expect(screen.queryByText('The Matrix (1999)')).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Sort'), 'title');
    await user.selectOptions(screen.getByLabelText('Kind'), 'book');
    expect(await screen.findByText('Nothing matches.')).toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem('requestarr.myRequests'))).toEqual({ show: 'ready', kind: 'book', sort: 'title', whose: 'mine' });

    // Kept on this browser: the page opens with the same choice.
    cleanup();
    renderAt('/requests');
    expect(await screen.findByText('Nothing matches.')).toBeInTheDocument();
    expect(screen.getByLabelText('Show')).toHaveValue('ready');
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(await screen.findByText('Alien (1979)')).toBeInTheDocument();
    expect(screen.getByLabelText('Sort')).toHaveValue('title');
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/requests/mine?show=all&sort=title')).toBe(true);
  });

  it('lets people cancel a request that is still waiting', async () => {
    let gone = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: () => reply(200, minePage(gone ? [] : [pendingReq])),
      'DELETE /api/requests/5': () => {
        gone = true;
        return reply(204, null);
      },
    });
    renderAt('/requests');
    const user = userEvent.setup();
    expect(await screen.findByText('The Matrix (1999)')).toBeInTheDocument();
    expect(screen.getByText('Pending approval')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(await screen.findByText("You haven't requested anything yet.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests/5' && i.method === 'DELETE')).toBe(true);
  });

  it('stops alerts for a request you joined, and never says who asked', async () => {
    let gone = false;
    const joined = { ...pendingReq, id: 7, user: null, following: true };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: () => reply(200, minePage(gone ? [] : [joined])),
      'DELETE /api/requests/7/follow': () => {
        gone = true;
        return reply(204, null);
      },
    });
    renderAt('/requests');
    const user = userEvent.setup();
    expect(await screen.findByText(/You'll be told too/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Stop alerts for The Matrix' }));
    expect(await screen.findByText("You won't be told about The Matrix any more.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests/7/follow' && i.method === 'DELETE')).toBe(true);
  });

  it('lets admins approve and decline with a reason', async () => {
    const other = { ...pendingReq, id: 6, title: 'Up', year: 2009, followers: ['teen', 'pal'] };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [pendingReq, other],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [pendingReq, other],
      'POST /api/requests/5/approve': () => reply(200, { ...pendingReq, status: 'approved' }),
      'POST /api/requests/6/decline': () => reply(200, { ...other, status: 'declined' }),
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    const first = (await screen.findByText('The Matrix (1999)')).closest('li');
    await user.click(within(first).getByRole('button', { name: 'Approve' }));
    const second = screen.getByText('Up (2009)').closest('li');
    expect(within(second).getAllByText(/kid, also teen, pal/)[0]).toBeInTheDocument();
    await user.click(within(second).getByRole('button', { name: 'Decline' }));
    await user.type(within(second).getByLabelText('Why decline Up'), 'Not this one');
    await user.click(within(second).getAllByRole('button', { name: 'Decline' })[1]);
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests/5/approve' && i.method === 'POST')).toBe(true);
    expect(bodyOf(fetchMock, 'POST', '/api/requests/6/decline')).toEqual({ reason: 'Not this one' });
  });

  it('keeps requests removed from Sonarr apart, out of Approve all', async () => {
    const gone = {
      ...pendingReq, id: 9, kind: 'tv', title: 'Tosh.0', year: 2009, seasons: [1], status: 'removed', error: 'Removed from Sonarr.',
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [pendingReq],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [gone],
      'GET /api/requests?limit=50': [pendingReq, gone],
      'POST /api/requests/5/approve': () => reply(200, { ...pendingReq, status: 'approved' }),
      'POST /api/requests/9/approve': () => reply(200, { ...gone, status: 'approved', error: null }),
      'POST /api/requests/9/decline': () => reply(200, { ...gone, status: 'declined' }),
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    const card = (await screen.findByRole('heading', { name: 'Removed from Radarr or Sonarr' })).closest('.card');
    const row = within(card).getByText('Tosh.0, season 1').closest('li');
    expect(within(row).getByText('Removed from Sonarr.')).toBeInTheDocument();
    // Approve all only covers what waits for approval.
    await user.click(screen.getByRole('button', { name: 'Approve all (1)' }));
    await user.click(screen.getByRole('button', { name: 'Yes, approve 1' }));
    expect(await screen.findByText('Approved and sent all 1.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/requests/9/approve')).toBe(false);
    // One at a time: send it again, or close it with a reason.
    await user.click(within(row).getByRole('button', { name: 'Send again' }));
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests/9/approve' && i.method === 'POST')).toBe(true);
    await user.click(within(row).getByRole('button', { name: 'Close' }));
    await user.type(within(row).getByLabelText('Why close Tosh.0'), 'Deleted on purpose');
    await user.click(within(row).getAllByRole('button', { name: 'Close' })[1]);
    expect(bodyOf(fetchMock, 'POST', '/api/requests/9/decline')).toEqual({ reason: 'Deleted on purpose' });
  });

  it('keeps Approvals from users', async () => {
    mockFetch({ 'GET /api/auth/status': status(kid) });
    renderAt('/');
    expect(await screen.findByText('My requests')).toBeInTheDocument();
    expect(screen.queryByText('Approvals')).not.toBeInTheDocument();
  });
});

describe('Settings sections', () => {
  it('opens on the list of pages and moves between sections by tab or drop-down', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
    });
    renderAt('/settings');
    const user = userEvent.setup();
    const pages = await screen.findByRole('navigation', { name: 'Settings pages' });
    await user.click(within(pages).getByRole('link', { name: /^Connections/ }));
    expect(await screen.findByRole('button', { name: 'Set up TMDB' })).toBeInTheDocument();
    expect(screen.getByLabelText('Settings section')).toHaveValue('connections');
    await user.click(screen.getByRole('link', { name: 'Email' }));
    expect(await screen.findByRole('button', { name: 'Set up email' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Set up TMDB' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Settings section')).toHaveValue('email');
    await user.selectOptions(screen.getByLabelText('Settings section'), 'connections');
    expect(await screen.findByRole('button', { name: 'Set up TMDB' })).toBeInTheDocument();
  });

  it('turns the cast photo badges off with Save changes', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'PUT /api/settings/photos': { badges: false },
    });
    renderAt('/settings/connections');
    const box = await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ });
    const user = userEvent.setup();
    // DESIGN-RULES B3.4: greyed "No changes" until something changes.
    expect(screen.getByRole('button', { name: 'No changes' })).toBeDisabled();
    expect(box).toBeChecked();
    await user.click(box);
    expect(box).not.toBeChecked();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/settings/photos' && i?.method === 'PUT')).toBe(false);
    // Discard puts it back; Save changes saves it.
    await user.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(box).toBeChecked();
    await user.click(box);
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByRole('button', { name: 'No changes' })).toBeDisabled();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/photos')).toEqual({ badges: false });
    expect(box).not.toBeChecked();
  });

  // The website runs on a data router (main.jsx), which can hold a move back.
  it('asks before leaving a Settings page with changes', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/limits': { days: 7, defaults: NO_LIMITS, better_per_day: 3 },
      'GET /api/settings/tracking': { minutes: 0, hooks: {}, last: {} },
    });
    const router = createMemoryRouter([{ path: '*', element: <App /> }], { initialEntries: ['/settings/connections'] });
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ }));
    const tabs = screen.getByRole('navigation', { name: 'Settings sections' });
    await user.click(within(tabs).getByRole('link', { name: 'Requests' }));
    const sure = await screen.findByRole('alertdialog', { name: 'Leave without saving?' });
    await user.click(within(sure).getByRole('button', { name: 'Cancel' }));
    expect(router.state.location.pathname).toBe('/settings/connections');
    expect(screen.getByRole('checkbox', { name: /Show a small badge on each photo/ })).not.toBeChecked();
    await user.click(within(tabs).getByRole('link', { name: 'Requests' }));
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Leave and discard' }));
    expect(await screen.findByRole('form', { name: 'Request limits' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/settings/requests');
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
  });

  it('asks before leaving with something typed in an open edit window', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/limits': { days: 7, defaults: NO_LIMITS, better_per_day: 3 },
      'GET /api/settings/tracking': { minutes: 0, hooks: {}, last: {} },
    });
    const router = createMemoryRouter([{ path: '*', element: <App /> }], { initialEntries: ['/settings/connections'] });
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up TMDB' }));
    await user.type(screen.getByLabelText('TMDB key'), 'tmdb-key');
    // The window's typing isn't the page's: the bar still has nothing to save.
    expect(screen.getByRole('button', { name: 'No changes' })).toBeDisabled();
    await act(async () => router.navigate('/settings/requests'));
    const sure = await screen.findByRole('alertdialog', { name: 'Leave without saving?' });
    await user.click(within(sure).getByRole('button', { name: 'Cancel' }));
    expect(router.state.location.pathname).toBe('/settings/connections');
    expect(screen.getByLabelText('TMDB key')).toHaveValue('tmdb-key');
    // Cancel in the window, and leaving no longer asks.
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    await act(async () => router.navigate('/settings/requests'));
    expect(await screen.findByRole('form', { name: 'Request limits' })).toBeInTheDocument();
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it('a link clicked while the page saves goes once it has saved', async () => {
    let finish;
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'PUT /api/settings/photos': () => new Promise((done) => { finish = () => done(reply(200, { badges: false })); }),
      'GET /api/settings/limits': { days: 7, defaults: NO_LIMITS, better_per_day: 3 },
      'GET /api/settings/tracking': { minutes: 0, hooks: {}, last: {} },
    });
    const router = createMemoryRouter([{ path: '*', element: <App /> }], { initialEntries: ['/settings/connections'] });
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await act(async () => router.navigate('/settings/requests'));
    expect(router.state.location.pathname).toBe('/settings/connections');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await act(async () => finish());
    expect(await screen.findByRole('form', { name: 'Request limits' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/settings/requests');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it('saves the page with Ctrl S, and says which card could not save', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'PUT /api/settings/photos': { badges: false },
      'GET /api/settings/links': { arcadarr: '', bookend: '', arcadarr_default: null },
      'PUT /api/settings/links': () => reply(422, { detail: 'That address must start with http:// or https://.' }),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ }));
    const links = screen.getByRole('form', { name: 'Links' });
    await user.type(within(links).getByRole('textbox', { name: 'Bookend' }), 'books');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
    await user.keyboard('{Control>}s{/Control}');
    expect(await within(links).findByRole('alert')).toHaveTextContent('That address must start with http:// or https://.');
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/photos')).toEqual({ badges: false });
    // The photos card saved; the links card is still changed.
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
    expect(await screen.findByText("Some changes weren't saved. The card says why.")).toBeInTheDocument();
    // Discard only puts back what wasn't saved: the photo badges stay off.
    await user.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(within(links).getByRole('textbox', { name: 'Bookend' })).toHaveValue('');
    expect(screen.getByRole('checkbox', { name: /Show a small badge on each photo/ })).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'No changes' })).toBeDisabled();
  });

  it('says so when Ctrl S has nothing to save', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
    });
    renderAt('/settings/connections');
    await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ });
    await userEvent.setup().keyboard('{Control>}s{/Control}');
    expect(await screen.findByText('No changes to save.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
  });

  it('saves an open edit window with Ctrl S, not the page under it', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'PUT /api/settings/tmdb': { key_set: true },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ }));
    await user.click(screen.getByRole('button', { name: 'Set up TMDB' }));
    await user.type(screen.getByLabelText('TMDB key'), 'tttttttttttttttt');
    await user.keyboard('{Control>}s{/Control}');
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/tmdb')).toEqual({ key: 'tttttttttttttttt' }));
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/settings/photos' && i?.method === 'PUT')).toBe(false);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
  });

  it('signs out from a page with changes without asking', async () => {
    let who = boss;
    mockFetch({
      'GET /api/auth/status': () => reply(200, who ? status(who) : { setup_needed: false, user: null }),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'POST /api/auth/logout': () => {
        who = null;
        return reply(200, {});
      },
    });
    const router = createMemoryRouter([{ path: '*', element: <App /> }], { initialEntries: ['/settings/connections'] });
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('checkbox', { name: /Show a small badge on each photo/ }));
    await user.click(screen.getByRole('button', { name: /^Account menu/ }));
    await user.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it("shows the server's version at the bottom", async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/system/status': { app: 'Requestarr', version: '0.9.0' },
    });
    renderAt('/settings');
    expect(await screen.findByText('Requestarr 0.9.0')).toBeInTheDocument();
  });
});

describe('Approvals', () => {
  const ask = (id, title, extra = {}) => ({
    id, kind: 'tv', title, year: null, status: 'pending', user: 'kid', seasons: [1], error: null, ...extra,
  });

  it('approves everything waiting, one at a time, and says which ones still failed', async () => {
    const panther = ask(1, 'The Pink Panther', {
      status: 'failed', error: "Sonarr couldn't find TVDB 100741.",
    });
    const beach = ask(2, 'Celebrity Ex on the Beach');
    const mario = ask(3, "Super Mario World: Mario & Yoshi's Adventure Land", { kind: 'movie' });
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [beach, mario],
      'GET /api/requests?status=failed': [panther],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      'POST /api/requests/1/approve': { ...panther },
      'POST /api/requests/2/approve': { ...beach, status: 'approved' },
      'POST /api/requests/3/approve': () => reply(502, { detail: 'Radarr answered 500.' }),
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Approve all (3)' }));
    expect(fetchMock.mock.calls.some(([, i]) => i && i.method === 'POST')).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Yes, approve 3' }));

    const done = await screen.findByText(/couldn't be sent and are still listed below/);
    expect(done.textContent).toBe("Approved and sent 1. 2 couldn't be sent and are still listed below:");
    expect(screen.getByText("The Pink Panther: Sonarr couldn't find TVDB 100741.")).toBeInTheDocument();
    expect(screen.getByText("Super Mario World: Mario & Yoshi's Adventure Land: Radarr answered 500.")).toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter(([, i]) => i && i.method === 'POST').map(([u]) => u);
    expect(posts).toEqual(['/api/requests/1/approve', '/api/requests/2/approve', '/api/requests/3/approve']);
  });

  it('asks first and can be called off', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [ask(5, 'Bluey'), ask(6, 'Severance')],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Approve all (2)' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('button', { name: 'Approve all (2)' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, i]) => i && i.method === 'POST')).toBe(false);
  });

  it('shows Approve all for a single request, and greys it out when nothing waits', async () => {
    const panther = ask(1, 'The Pink Panther', { status: 'failed', error: "Sonarr couldn't find it." });
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [panther],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Approve all (1)' }));
    expect(screen.getByText(/Approve and send the 1 waiting request\? It couldn't be sent before/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Yes, approve 1' })).toBeInTheDocument();
  });

  it('keeps Approve all at the top, greyed out, when nothing waits', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
    });
    renderAt('/approvals');
    expect(await screen.findByText('Nothing waiting.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve all' })).toBeDisabled();
  });
});

describe('Apps', () => {
  it('makes a key for The Vault, shows it once, and removes it', async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { arcadarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/apps': [],
      'POST /api/settings/apps': () =>
        reply(201, {
          id: 4, name: 'The Vault', prefix: 'rqa_abcd', created_at: '2026-12-11T10:00:00', last_used_at: null,
          key: 'rqa_abcd-made-up-for-the-test',
        }),
      'DELETE /api/settings/apps/4': () => reply(204, null),
    });
    renderAt('/settings/apps');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('App name'), 'The Vault');
    await user.click(screen.getByRole('button', { name: 'Make a key' }));
    expect(await screen.findByText('rqa_abcd-made-up-for-the-test')).toBeInTheDocument();
    expect(screen.getByText(/It won't be shown again/)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/apps')).toEqual({ name: 'The Vault', scope: 'app' });
    // Cancel keeps it.
    await user.click(screen.getByRole('button', { name: 'Remove the key for The Vault' }));
    await user.click(within(screen.getByRole('alertdialog', { name: 'Remove the key for The Vault?' })).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'DELETE')).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Remove the key for The Vault' }));
    // The app's own window asks first (never the browser's pop-up), with Cancel focused.
    const sure = screen.getByRole('alertdialog', { name: 'Remove the key for The Vault?' });
    expect(within(sure).getByText('The Vault stops working with Requestarr until you give it a new key.')).toBeInTheDocument();
    expect(within(sure).getByRole('button', { name: 'Cancel' })).toHaveFocus();
    await user.click(within(sure).getByRole('button', { name: 'Remove key' }));
    await vi.waitFor(() => expect(screen.queryByText('rqa_abcd-made-up-for-the-test')).not.toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Remove the key for The Vault' })).not.toBeInTheDocument();
  });
});

describe('Asking first', () => {
  // The question belongs to the page that asked: going Back answers no.
  it('closes an open question and does nothing when you go Back', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/apps': [{ id: 4, name: 'The Vault', scope: 'app', hint: 'rqa_abcd', made_at: '2026-12-01T10:00:00Z', used_at: null }],
      'DELETE /api/settings/apps/4': () => reply(204, null),
    });
    const router = createMemoryRouter([{ path: '*', element: <App /> }], { initialEntries: ['/requests', '/settings/apps'], initialIndex: 1 });
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Remove the key for The Vault' }));
    expect(screen.getByRole('alertdialog', { name: 'Remove the key for The Vault?' })).toBeInTheDocument();
    await act(() => router.navigate(-1));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(router.state.location.pathname).toBe('/requests');
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'DELETE')).toBe(false);
  });
});

describe('Connections', () => {
  it("shows each app's own port in the example address", async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: none, sonarr: none, lidarr: none, bindarr: none, arcadarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/reach': { servers: {} },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    // Bindarr listens on 8000 and Arcadarr on 6502 (their own Dockerfiles).
    for (const [name, example] of [['Bindarr', 'http://192.168.1.10:8000'], ['Arcadarr', 'http://192.168.1.10:6502']]) {
      await user.click(await screen.findByRole('button', { name: `Set up ${name}` }));
      const dialog = screen.getByRole('dialog', { name: `Set up ${name}` });
      expect(within(dialog).getByLabelText(`${name} address`)).toHaveAttribute('placeholder', example);
      await user.keyboard('{Escape}');
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    }
  });

  it('sets up Audiobookshelf with a podcast library, its folder and the episodes to keep', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { audiobookshelf: none },
      'GET /api/settings/tmdb': { key_set: false },
      'POST /api/settings/services/audiobookshelf/test': {
        version: '2.30.0', root_folders: [], quality_profiles: [],
        libraries: [
          { id: 'lib-a', name: 'Podcasts', folders: [{ id: 'fold-1', path: '/podcasts' }] },
          { id: 'lib-b', name: 'Kids podcasts', folders: [{ id: 'fold-2', path: '/kids' }, { id: 'fold-3', path: '/more' }] },
        ],
      },
      'PUT /api/settings/services/audiobookshelf': {
        url: 'http://192.168.1.10:13378', library_id: 'lib-b', library_name: 'Kids podcasts', folder_id: 'fold-3',
        folder_path: '/more', keep_episodes: 0, api_key_set: true, ready: true,
      },
      'GET /api/settings/reach': { audiobookshelf: { state: 'ok', since: null, why: null } },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up Audiobookshelf' }));
    const setUp = screen.getByRole('dialog', { name: 'Set up Audiobookshelf' });
    expect(within(setUp).getByLabelText('Audiobookshelf address')).toHaveAttribute('placeholder', 'http://192.168.1.10:13378');
    expect(within(setUp).getByText('Press Test to load its podcast libraries.')).toBeInTheDocument();
    await user.type(within(setUp).getByLabelText('Audiobookshelf address'), 'http://192.168.1.10:13378');
    await user.type(within(setUp).getByLabelText('Audiobookshelf API key'), 'pasted-key');
    await user.click(within(setUp).getByRole('button', { name: 'Test' }));
    expect(await within(setUp).findByText('Connected to Audiobookshelf 2.30.0.')).toBeInTheDocument();
    expect(within(setUp).getByLabelText('Audiobookshelf folder')).toHaveDisplayValue('/podcasts');
    // Another library: its own folders.
    await user.selectOptions(within(setUp).getByLabelText('Audiobookshelf podcast library'), 'lib-b');
    expect(within(setUp).getByLabelText('Audiobookshelf folder')).toHaveDisplayValue('/kids');
    await user.selectOptions(within(setUp).getByLabelText('Audiobookshelf folder'), 'fold-3');
    const keep = within(setUp).getByLabelText('Audiobookshelf episodes to keep');
    expect(keep).toHaveValue('10');
    await user.clear(keep);
    await user.type(keep, 'lots');
    expect(within(setUp).getByRole('button', { name: 'Save' })).toBeDisabled();
    // It says why Save is off.
    expect(keep).toHaveAccessibleDescription('Type a whole number from 0 to 1000.');
    await user.clear(keep);
    await user.type(keep, '0');
    await user.click(within(setUp).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/audiobookshelf')).toEqual({
      url: 'http://192.168.1.10:13378', api_key: 'pasted-key', library_id: 'lib-b', folder_id: 'fold-3', keep_episodes: 0,
    });
    expect(screen.getByText('Kids podcasts')).toBeInTheDocument();
    expect(screen.getByText('/more')).toBeInTheDocument();
    expect(screen.getByText('All of them')).toBeInTheDocument();
    // Saved, Edit shows what's saved without a Test.
    await user.click(screen.getByRole('button', { name: 'Edit Audiobookshelf' }));
    const editing = screen.getByRole('dialog', { name: 'Edit Audiobookshelf' });
    expect(within(editing).getByLabelText('Audiobookshelf podcast library')).toHaveDisplayValue('Kids podcasts');
    expect(within(editing).getByLabelText('Audiobookshelf folder')).toHaveDisplayValue('/more');
    expect(within(editing).getByLabelText('Audiobookshelf episodes to keep')).toHaveValue('0');
  });

  it('tests Radarr, loads its folders and saves without showing the key again', async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: { ...none, minimum_availability: 'released' }, sonarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'POST /api/settings/services/radarr/test': {
        version: '5.0.0',
        root_folders: [{ path: '/movies', free_space: 1 }],
        quality_profiles: [{ id: 4, name: 'HD-1080p' }, { id: 7, name: 'Space saver' }],
      },
      'PUT /api/settings/services/radarr': {
        id: 1, url: 'http://192.168.1.10:7878', root_folder: '/movies', quality_profile_id: 7,
        quality_profile_name: 'Space saver', minimum_availability: 'released', api_key_set: true, ready: true,
      },
      'GET /api/settings/reach': { servers: { 1: { state: 'ok', since: null, why: null } } },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    // Not set up: grey, with Set up, which opens its edit window.
    expect(await screen.findAllByText('Not set up yet.')).not.toHaveLength(0);
    await user.click(screen.getByRole('button', { name: 'Set up Radarr' }));
    const setUp = screen.getByRole('dialog', { name: 'Set up Radarr' });
    expect(within(setUp).getByLabelText('Radarr address')).toHaveFocus();
    expect(within(setUp).getByText('Press Test to load its folders and quality profiles.')).toBeInTheDocument();
    expect(within(setUp).getByRole('button', { name: 'Save' })).toBeDisabled();
    await user.type(within(setUp).getByLabelText('Radarr address'), 'http://192.168.1.10:7878');
    await user.type(within(setUp).getByLabelText('Radarr API key'), 'pasted-key');
    // Test checks what's typed, before anything is saved.
    await user.click(within(setUp).getByRole('button', { name: 'Test' }));
    expect(await within(setUp).findByText('Connected to Radarr 5.0.0.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/services/radarr/test')).toEqual({ url: 'http://192.168.1.10:7878', api_key: 'pasted-key' });
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
    await user.selectOptions(within(setUp).getByLabelText('Radarr quality profile'), '7');
    await user.click(within(setUp).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/radarr')).toEqual({
      url: 'http://192.168.1.10:7878', api_key: 'pasted-key', root_folder: '/movies',
      quality_profile_id: 7, minimum_availability: 'released', tags: [], tag_requester: false,
      anime_root_folder: null, anime_quality_profile_id: null, anime_tags: [],
    });
    // Connected only once it has answered (asked again after the save).
    expect(await screen.findByText('Connected')).toBeInTheDocument();
    // Saved, it shows read-only until Edit: no fields to change by accident.
    expect(screen.queryByLabelText('Radarr API key')).not.toBeInTheDocument();
    expect(screen.getByText('Space saver')).toBeInTheDocument();
    expect(screen.getByText('Once released')).toBeInTheDocument();
    expect(screen.getByText('Saved (hidden)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Radarr' }));
    const editing = screen.getByRole('dialog', { name: 'Edit Radarr' });
    expect(within(editing).getByLabelText('Radarr API key')).toHaveValue('');
    expect(within(editing).getByLabelText('Radarr address')).toHaveValue('http://192.168.1.10:7878');
    expect(within(editing).getByLabelText('Radarr address')).toHaveFocus();
    // Saved settings show at once, no Test needed to see them.
    expect(within(editing).getByLabelText('Radarr quality profile')).toHaveDisplayValue('Space saver');
    await user.clear(within(editing).getByLabelText('Radarr address'));
    await user.click(within(editing).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText('http://192.168.1.10:7878')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Radarr' }));
    expect(screen.getByLabelText('Radarr address')).toHaveValue('http://192.168.1.10:7878');
  });

  it('names the saved profile even when it was saved before names were kept', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {
        radarr: {
          url: 'http://192.168.1.10:7878', root_folder: '/movies', quality_profile_id: 4,
          minimum_availability: 'announced', api_key_set: true, ready: true,
        },
      },
      'GET /api/settings/tmdb': { key_set: true },
      'POST /api/settings/services/radarr/test': {
        version: '5.0.0', root_folders: [], quality_profiles: [{ id: 4, name: 'HD-1080p' }],
      },
    });
    renderAt('/settings/connections');
    expect(await screen.findByText('HD-1080p')).toBeInTheDocument();
    expect(screen.getByText('Once announced')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/services/radarr/test')).toEqual({
      url: 'http://192.168.1.10:7878', api_key: null,
    });
    // The TMDB key is saved too: read-only, with its own Edit button.
    expect(screen.queryByLabelText('TMDB key')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit TMDB' })).toBeInTheDocument();
  });

  it('gives every card the room the tallest one needs, and Edit changes no other card', async () => {
    const saved = { root_folder: '/tv', quality_profile_id: 4, quality_profile_name: 'HD-1080p', api_key_set: true, ready: true };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {
        sonarr: { ...saved, url: 'http://sonarr.test' },
        bindarr: { url: 'http://bindarr.test', api_key_set: true, ready: true },
      },
      'GET /api/settings/tmdb': { key_set: true },
    });
    // jsdom lays nothing out: 20 px a line in a list, 1 px a letter in a description.
    const height = (el) => {
      if ('cardBody' in el.dataset) return 20 * el.querySelectorAll('dt').length;
      return 'cardHead' in el.dataset ? el.textContent.length : 0;
    };
    const measured = vi.spyOn(Element.prototype, 'getBoundingClientRect')
      .mockImplementation(function rect() { return { height: height(this) }; });
    const width = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1200);
    try {
      renderAt('/settings/connections');
      const user = userEvent.setup();
      const edit = await screen.findByRole('button', { name: 'Edit Sonarr' });
      await screen.findByRole('button', { name: 'Edit TMDB' });
      const grid = edit.closest('.grid');
      const room = () => ['--card-head', '--card-body'].map((v) => grid.style.getPropertyValue(v));
      const longest = Math.max(...[...grid.querySelectorAll('[data-card-head]')].map((el) => el.textContent.length));
      // Sonarr has the longest list: seven lines.
      await waitFor(() => expect(room()).toEqual([`${longest}px`, '140px']));
      // An edit window opens over the page: the cards keep their room.
      width.mockReturnValue(1185);
      await user.click(edit);
      expect(screen.getByLabelText('Sonarr address')).toBeInTheDocument();
      expect(room()).toEqual([`${longest}px`, '140px']);
      await user.click(screen.getByRole('button', { name: 'Cancel' }));
      expect(room()).toEqual([`${longest}px`, '140px']);
      // A smaller window is measured afresh, and Sonarr's list is still the longest.
      width.mockReturnValue(900);
      grid.style.setProperty('--card-body', '1px');
      await user.click(screen.getByRole('button', { name: 'Edit TMDB' }));
      await waitFor(() => expect(room()[1]).toBe('140px'));
    } finally {
      measured.mockRestore();
      width.mockRestore();
    }
  });
});

const AV = { movie: 'x', tv: 'x' };
function reason(type, label, labels, noteNeeded = false) {
  return { type, label, labels, kinds: Object.keys(labels).sort(), note_needed: noteNeeded };
}
const problemTypes = [
  reason('sound', 'No sound, or sound out of sync', { movie: 'No sound, or sound out of sync', tv: 'No sound, or sound out of sync' }),
  reason('audio', 'Wrong language', { ...AV, movie: 'Wrong language', tv: 'Wrong language' }),
  reason('play', "Won't play or open", { movie: "Won't play, or stops partway", tv: "Won't play, or stops partway", book: "Won't open" }),
  reason('wrong', 'Wrong file', { movie: 'Wrong movie', tv: 'Wrong show or episode', book: 'Wrong book' }),
  reason('episodes', 'Missing episodes', { tv: 'Missing episodes' }),
  reason('other', 'Something else', { movie: 'Something else', tv: 'Something else', book: 'Something else' }, true),
];

describe("A book that isn't listed", () => {
  const book = {
    kind: 'book', title: 'Hyperion', author: 'Dan Simmons', authors: ['Dan Simmons'], series: null, year: 1989, provider: 'google_books',
    foreign_id: 'gb-1', poster: null, overview: '', state: 'none',
    formats: [{ format: 'ebook', state: 'available' }, { format: 'audiobook', state: 'none' }],
  };
  const lost = {
    ...pendingReq, id: 31, kind: 'book', title: 'The Lost Pilgrim', author: 'Dan Simmons', year: null, tmdb_id: null, formats: ['ebook'],
    provider: null, foreign_id: null, user: 'kid',
    unlisted: {
      waiting: true, title: 'The Lost Pilgrim', author: 'Dan Simmons', series: 'Hyperion Cantos',
      ref: 'https://example.test/lost', note: 'For my book club.',
    },
  };

  it('can be asked for when a search finds nothing', async () => {
    window.localStorage.clear();
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=book&q=lost%20pilgrim': [],
      'POST /api/requests/unlisted': () => reply(201, { ...lost, joined: false }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    expect(screen.queryByRole('button', { name: "Can't find it? Ask for it" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('Search'), 'lost pilgrim');
    await searchNow(user);
    expect(await screen.findByText('Nothing found for “lost pilgrim”')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: "Can't find it? Ask for it" }));
    const form = within(screen.getByRole('form', { name: 'Ask for a book' }));
    expect(form.getByLabelText('Title')).toHaveValue('lost pilgrim');
    await user.click(form.getByRole('button', { name: 'Ask for it' }));
    expect(form.getByRole('alert')).toHaveTextContent("Type the book's title and who wrote it.");
    await user.type(form.getByLabelText('Author'), 'Dan Simmons');
    await user.type(form.getByLabelText('Link or ISBN (optional)'), '9780553283686');
    await user.click(form.getByRole('radio', { name: 'Both' }));
    await user.click(form.getByRole('button', { name: 'Ask for it' }));
    expect(await screen.findByText(
      "The Lost Pilgrim is asked for. An admin will look for it, and you'll be told either way.",
    )).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Ask for a book' })).not.toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/unlisted')).toEqual({
      title: 'lost pilgrim', author: 'Dan Simmons', ref: '9780553283686', formats: ['ebook', 'audiobook'],
    });
  });

  it('can be asked for at the end of the results, and says why not', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=book&q=hyperion&keep=false': [book],
      'GET /api/search?kind=movie&q=hyperion': [matrix],
      'POST /api/requests/unlisted': () => reply(409, { detail: "You already asked for that book. It's on your My requests." }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    await user.type(screen.getByLabelText('Search'), 'hyperion');
    await searchNow(user);
    expect(await screen.findByText('The Matrix')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: "Can't find it? Ask for it" })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Movies' }));
    await user.click(screen.getByRole('button', { name: 'Books' }));
    await user.click(await screen.findByRole('button', { name: "Can't find it? Ask for it" }));
    await user.type(screen.getByLabelText('Author'), 'Dan Simmons');
    await user.click(screen.getByRole('button', { name: 'Ask for it' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('You already asked for that book.');
    await user.click(screen.getByRole('button', { name: 'Never mind' }));
    expect(screen.getByRole('button', { name: "Can't find it? Ask for it" })).toBeInTheDocument();
  });

  it('says where it stands on My requests', async () => {
    const found = {
      ...lost, id: 32, title: 'Hyperion', status: 'approved', provider: 'google_books', foreign_id: 'gb-1',
      unlisted: { ...lost.unlisted, waiting: false },
    };
    mockFetch({ 'GET /api/auth/status': status(kid), [MINE]: minePage([lost, found]) });
    renderAt('/requests');
    const row = (await screen.findByText('The Lost Pilgrim by Dan Simmons (ebook)')).closest('li');
    expect(within(row).getByText('Not listed')).toBeInTheDocument();
    expect(row).toHaveTextContent('Waiting for an admin to find it');
    expect(row).toHaveTextContent('Series: Hyperion Cantos');
    expect(within(row).getByRole('link', { name: 'https://example.test/lost' })).toHaveAttribute('rel', 'noopener noreferrer');
    const other = screen.getByRole('link', { name: 'Hyperion by Dan Simmons (ebook)' }).closest('li');
    expect(other).toHaveTextContent('Asked for as: The Lost Pilgrim by Dan Simmons');
    expect(within(other).queryByText('Not listed')).not.toBeInTheDocument();
  });

  it('is found by the admin, who presses the right book', async () => {
    let waiting = [lost];
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': () => reply(200, waiting),
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      'GET /api/search?kind=book&q=The%20Lost%20Pilgrim%20Dan%20Simmons&keep=false': [],
      'GET /api/search?kind=book&q=hyperion&keep=false': [book],
      'POST /api/requests/31/match': () => { waiting = []; return reply(200, { ...lost, status: 'approved' }); },
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    // It can't just be approved, one by one or all at once.
    const find = await screen.findByRole('button', { name: 'Find The Lost Pilgrim' });
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve all' })).toBeDisabled();
    await user.click(find);
    // It looks for what they typed at once.
    expect(await screen.findByText('Nothing found for “The Lost Pilgrim Dan Simmons”')).toBeInTheDocument();
    const box = screen.getByLabelText('Find the book for The Lost Pilgrim');
    expect(box).toHaveValue('The Lost Pilgrim Dan Simmons');
    await user.clear(box);
    await user.type(box, 'hyperion');
    await user.click(screen.getByRole('button', { name: 'Search' }));
    const pick = await screen.findByRole('button', { name: "It's Hyperion by Dan Simmons" });
    expect(screen.getByText('Ebook: On the server')).toBeInTheDocument();
    await user.click(pick);
    expect(await screen.findByText('Nothing waiting.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/31/match')).toEqual({ provider: 'google_books', foreign_id: 'gb-1' });
  });

  it('is declined only with a reason', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [lost],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      'POST /api/requests/31/decline': { ...lost, status: 'declined' },
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Decline' }));
    const [, confirm] = screen.getAllByRole('button', { name: 'Decline' });
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText('Why decline The Lost Pilgrim'), 'Out of print.');
    await user.click(confirm);
    expect(bodyOf(fetchMock, 'POST', '/api/requests/31/decline')).toEqual({ reason: 'Out of print.' });
  });

  it('only makes a link of a web address', () => {
    expect(webLink('https://example.test/a?b=c')).toBe('https://example.test/a?b=c');
    for (const words of ['javascript:alert(1)', '9780553283686', 'see https://x.test', 'data:text/html,x', '', null]) expect(webLink(words)).toBeNull();
    expect(unlistedLines({ unlisted: { waiting: true } })).toEqual([]);
    expect(unlistedLines({ title: 'Emma' })).toEqual([]);
  });
});

describe('Books still being looked for', () => {
  const emma = { ...pendingReq, id: 9, kind: 'book', title: 'Emma', author: 'Jane Austen', formats: ['ebook'], status: 'approved' };
  const at = (h, m) => {
    const d = new Date();
    d.setHours(h, m, 0, 0);
    return d.toISOString();
  };

  it('says so on My requests, a line for each format', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([
        { ...emma, searches: [{ format: 'ebook', last_searched_at: at(9, 15), misses: 3 }] },
        {
          ...emma, id: 10, title: 'Persuasion', formats: ['ebook', 'audiobook'],
          searches: [
            { format: 'ebook', last_searched_at: at(21, 5), misses: 1 },
            { format: 'audiobook', last_searched_at: null, misses: 0 },
          ],
        },
        // An older server says nothing about it: only what it always said.
        { ...emma, id: 11, title: 'Lady Susan' },
      ]),
    });
    renderAt('/requests');
    const row = (name) => screen.getByText(name).closest('li');
    expect(await screen.findByText(
      'Still looking. Last checked today at 9:15 AM. No copy has turned up yet, and it keeps checking by itself.',
    )).toBeInTheDocument();
    const both = within(row('Persuasion by Jane Austen (ebook and audiobook)'));
    expect(both.getByText(/^Ebook: still looking\. Last checked today at 9:05 PM\./)).toBeInTheDocument();
    expect(both.getByText('Audiobook: waiting for its first check. After that it keeps checking by itself.')).toBeInTheDocument();
    expect(row('Lady Susan by Jane Austen (ebook)')).not.toHaveTextContent(/looking|check/);
    expect(row('Lady Susan by Jane Austen (ebook)')).toHaveTextContent('Approved');
  });

  it('says so on the admin list too', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [
        { ...emma, user: 'kid', searches: [{ format: 'ebook', last_searched_at: at(9, 15), misses: 3 }] },
      ],
    });
    renderAt('/approvals');
    expect(await screen.findByText(/^Still looking\. Last checked today at 9:15 AM\./)).toBeInTheDocument();
  });

  it('puts the time in words', () => {
    const now = new Date(2026, 11, 16, 8, 0);
    expect(checkedWhen(new Date(2026, 11, 16, 0, 5).toISOString(), now)).toBe('today at 12:05 AM');
    expect(checkedWhen(new Date(2026, 11, 15, 12, 30).toISOString(), now)).toBe('yesterday at 12:30 PM');
    expect(checkedWhen(new Date(2026, 11, 3, 9, 15).toISOString(), now)).toBe('Dec 3, 2026, 9:15 AM');
    // The last look found one that didn't work out: "no copy yet" would be wrong.
    const found = [{ format: 'ebook', last_searched_at: new Date(2026, 11, 16, 7, 0).toISOString(), misses: 0 }];
    expect(lookingLines(found, false, now)).toEqual(['Still looking. Last checked today at 7:00 AM. It keeps checking by itself.']);
    expect(lookingLines(undefined, true)).toEqual([]);
  });
});

describe('Following requests and problems', () => {
  it('shows downloading and reports a problem with a ready request', async () => {
    const ready = { ...pendingReq, id: 7, status: 'available', available_at: '2026-12-10T20:00:00+00:00' };
    const busy = { ...pendingReq, id: 8, title: 'Up', year: 2009, status: 'downloading', badge: { stage: 'downloading', percent: 40, left: 600 } };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([ready, busy]),
      'GET /api/problems/types': problemTypes,
      'POST /api/problems': () => reply(201, { id: 3, status: 'open' }),
    });
    renderAt('/requests');
    const user = userEvent.setup();
    expect(await screen.findByText(/Downloading/)).toBeInTheDocument();
    const row = screen.getByText('The Matrix (1999)').closest('li');
    await user.click(within(row).getByRole('button', { name: 'Report a problem' }));
    const reasons = await within(row).findByRole('group', { name: "What's wrong with The Matrix?" });
    // Only the reasons that fit a movie, in a movie's words, with Other last.
    expect(within(reasons).getAllByRole('radio').map((r) => r.closest('label').textContent)).toEqual([
      'No sound, or sound out of sync', 'Wrong language', "Won't play, or stops partway", 'Wrong movie',
      'Other: type your own',
    ]);
    await user.click(within(row).getByRole('button', { name: 'Send report' }));
    expect(within(row).getByRole('alert')).toHaveTextContent("Pick what's wrong.");
    await user.click(within(reasons).getByLabelText('Other: type your own'));
    await user.click(within(row).getByRole('button', { name: 'Send report' }));
    expect(within(row).getByRole('alert')).toHaveTextContent("Say a few words about what's wrong.");
    await user.type(within(row).getByLabelText("What's wrong?"), 'The ending is cut off');
    expect(within(row).getByText('A time like 1:12:30, or words like “the whole movie”.')).toBeInTheDocument();
    await user.type(within(row).getByLabelText(/When does it happen/), 'Whole movie is out of sync ');
    await user.click(within(row).getByRole('button', { name: 'Send report' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Thanks. An admin will look at it.');
    expect(bodyOf(fetchMock, 'POST', '/api/problems')).toEqual({
      request_id: 7, type: 'other', note: 'The ending is cut off', at: 'Whole movie is out of sync',
    });
  });

  it('reports a problem with something search shows on the server', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=matrix': [matrix, owned],
      'GET /api/problems/types': problemTypes,
      'POST /api/problems': () => reply(201, { id: 4, status: 'open' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    await user.type(screen.getByLabelText('Search'), 'matrix');
    await searchNow(user);
    const buttons = await screen.findAllByRole('button', { name: /^Report a problem with / });
    expect(buttons).toHaveLength(1);
    expect(screen.getAllByRole('img', { name: 'Movie' })).toHaveLength(2);
    await user.click(buttons[0]);
    await user.click(await screen.findByLabelText('Wrong language'));
    await user.type(screen.getByLabelText(/When does it happen/), 'an hour in');
    await user.click(screen.getByLabelText('Wrong movie'));
    expect(screen.queryByLabelText(/When does it happen/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Send report' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Thanks. An admin will look at it.');
    expect(bodyOf(fetchMock, 'POST', '/api/problems')).toEqual({ kind: 'movie', tmdb_id: 604, type: 'wrong', note: null });
  });

  const report = {
    id: 3, type: 'audio', type_label: 'Wrong language', note: 'German', status: 'open', answer: null,
    kind: 'movie', title: 'The Matrix', year: 1999, poster: null, platform_name: null, request_id: 5,
    user_id: 2, user: 'kid', resolved_by: null, created_at: '2026-12-10T18:00:00+00:00', resolved_at: null,
    at_time: '1:12:30', season: null, episode: null, where: 'At 1:12:30', fix: null, fix_at: null, fix_detail: null,
    can_fix: { replace: true, search: true, why: null },
  };

  it('lets admins answer reports', async () => {
    let answered = false;
    const history = [
      { at: '2026-12-10T18:00:00+00:00', status: 'open', label: 'Reported', by: 'kid', note: null },
      { at: '2026-12-10T19:00:00+00:00', status: 'resolved', label: 'Fixed', by: 'Boss', note: 'Swapped it' },
    ];
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': () => reply(200, answered ? [] : [report]),
      'GET /api/problems?status=resolved': [{ ...report, status: 'resolved', answer: 'Swapped it', resolved_by: 'Boss', history }],
      'POST /api/problems/3/status': () => {
        answered = true;
        return reply(200, { ...report, status: 'resolved' });
      },
    });
    renderAt('/problems');
    const user = userEvent.setup();
    expect(await screen.findByText('The Matrix (1999)')).toBeInTheDocument();
    expect(screen.getByText(/kid/)).toBeInTheDocument();
    await user.type(screen.getByLabelText('Note about The Matrix'), 'Swapped it');
    await user.click(screen.getByRole('button', { name: 'Mark fixed' }));
    expect(await screen.findByText('No reports here.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/problems/3/status')).toEqual({ status: 'resolved', note: 'Swapped it' });
    await user.click(screen.getByRole('button', { name: 'Done' }));
    expect(await screen.findByText('Boss: Swapped it')).toBeInTheDocument();
    expect(within(screen.getByRole('list', { name: 'History of The Matrix' })).getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Reopen The Matrix' })).toBeInTheDocument();
  });

  it("marks reports in progress or can't fix, with a note", async () => {
    let now = report;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': () => reply(200, now.status === 'wontfix' ? [] : [now]),
      'POST /api/problems/3/status': (init) => {
        const body = JSON.parse(init.body);
        if (body.status === 'wontfix' && !body.note) return reply(422, { detail: "Say why it can't be fixed." });
        now = { ...report, status: body.status, status_label: body.status === 'working' ? 'In progress' : "Can't fix", answer: body.note };
        return reply(200, now);
      },
    });
    renderAt('/problems');
    const user = userEvent.setup();
    expect(await screen.findByText('The Matrix (1999)')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Note about The Matrix'), 'Looking for an English copy');
    await user.click(screen.getByRole('button', { name: 'In progress' }));
    expect(await screen.findByText('In progress: Looking for an English copy')).toBeInTheDocument();
    // The line holds the time in a <time> (when it was sent, exact time on hover).
    const line = screen.getByText((_, el) => /Wrong language · At 1:12:30 · kid · .+ · In progress$/.test(el?.textContent ?? '') && el.tagName === 'DIV');
    expect(line.querySelector('time')).toHaveAttribute('title');
    expect(screen.getByLabelText('Note about The Matrix')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: "Can't fix" }));
    expect(await screen.findByRole('alert')).toHaveTextContent("Say why it can't be fixed.");
    await user.type(screen.getByLabelText('Note about The Matrix'), 'No English copy exists');
    await user.click(screen.getByRole('button', { name: "Can't fix" }));
    expect(await screen.findByText('No reports here.')).toBeInTheDocument();
    const bodies = fetchMock.mock.calls.filter(([u, i]) => u === '/api/problems/3/status' && i.method === 'POST').map(([, i]) => JSON.parse(i.body));
    expect(bodies).toEqual([
      { status: 'working', note: 'Looking for an English copy' },
      { status: 'wontfix', note: null },
      { status: 'wontfix', note: 'No English copy exists' },
    ]);
  });

  it('lets admins pick a replacement copy, which names the file it deletes', async () => {
    let fixing = false;
    const copy = {
      guid: 'g-good', indexer_id: 2, indexer: 'Nyaa', title: 'The.Matrix.1999.1080p.English', quality: 'Bluray-1080p',
      size: 9_000_000_000, languages: ['English'], seeders: 40, leechers: 2, protocol: 'torrent', age_days: 12,
      full_season: false, rejected: false, rejections: [],
    };
    const skipped = { ...copy, guid: 'g-same', title: 'The.Matrix.1999.GERMAN', rejected: true, rejections: ['Not an upgrade'] };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': () => reply(200, [fixing
        ? { ...report, fix: 'replace', fix_detail: 'Downloading The.Matrix.1999.1080p.English. Deleted Matrix.GERMAN.mkv' }
        : report]),
      'GET /api/problems/3/files': { files: ['Matrix.GERMAN.mkv'], missing_only: false },
      'GET /api/problems/3/releases': [copy, skipped],
      'POST /api/problems/3/replace': () => {
        fixing = true;
        return reply(200, { ...report, fix: 'replace' });
      },
    });
    renderAt('/problems');
    const user = userEvent.setup();
    expect(await screen.findByText(/Wrong language · At 1:12:30 · kid/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Pick a replacement' }));
    const list = await screen.findByRole('list', { name: 'Copies of The Matrix' });
    expect(within(list).getAllByText('Bluray-1080p · 9.0 GB · English · 40 seeders · Nyaa · 12 days old')).toHaveLength(2);
    expect(within(list).getByText('Radarr would skip it: Not an upgrade')).toBeInTheDocument();
    await user.click(within(list).getByRole('button', { name: 'Use The.Matrix.1999.1080p.English' }));
    expect(screen.getByRole('group', { name: 'Are you sure?' })).toHaveTextContent(
      'Download The.Matrix.1999.1080p.English? This deletes Matrix.GERMAN.mkv from the server',
    );
    await user.click(screen.getByRole('button', { name: 'Yes, replace it' }));
    expect(await screen.findByText(/It closes by itself when the new copy is on the server/)).toBeInTheDocument();
    expect(screen.getByText(/Being fixed/)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/problems/3/replace')).toEqual({ guid: 'g-good', indexer_id: 2 });
  });

  it('lets admins search again, and says when a report can only be marked fixed', async () => {
    const season = { ...report, kind: 'tv', title: 'Breaking Bad', year: 2008, season: 1, where: 'Season 1' };
    const whole = { ...report, id: 4, kind: 'tv', title: 'Lost', where: null, can_fix: { replace: false, search: false, why: "It doesn't say which season." } };
    const book = { ...report, id: 5, kind: 'book', title: 'Hyperion', where: null, can_fix: { replace: false, search: false, why: null } };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': [season, whole, book],
      'GET /api/problems/3/files': { files: ['S01E01.mkv', 'S01E02.mkv', 'S01E03.mkv', 'S01E04.mkv'], missing_only: false },
      'POST /api/problems/3/search': () => reply(200, { ...season, fix: 'search' }),
    });
    renderAt('/problems');
    const user = userEvent.setup();
    const row = (await screen.findByText('Breaking Bad (2008)')).closest('li');
    await user.click(within(row).getByRole('button', { name: 'Search again' }));
    expect(await within(row).findByRole('group', { name: 'Are you sure?' })).toHaveTextContent(
      'Search for a new copy of Breaking Bad? This deletes S01E01.mkv, S01E02.mkv and 2 more from the server',
    );
    await user.click(within(row).getByRole('button', { name: 'Yes, delete and search' }));
    await vi.waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/problems/3/search' && i.method === 'POST')).toBe(true));
    const lost = screen.getByText('Lost (1999)').closest('li');
    expect(within(lost).queryByRole('button', { name: 'Search again' })).not.toBeInTheDocument();
    expect(within(lost).getByText(/doesn't say which season/)).toBeInTheDocument();
    const hyperion = screen.getByText('Hyperion (1999)').closest('li');
    expect(within(hyperion).getByRole('button', { name: 'Mark fixed' })).toBeInTheDocument();
    expect(within(hyperion).queryByText(/Can't replace/)).not.toBeInTheDocument();
  });

  it('asks which copy of a book is bad before searching again', async () => {
    const book = { ...report, id: 5, kind: 'book', title: 'Hyperion', where: null, can_fix: { replace: false, search: true, why: null } };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': [book],
      'GET /api/problems/5/files': {
        files: ['Hyperion.epub', 'Hyperion (audio)'], missing_only: false,
        choices: [
          { part: 'ebook', label: 'Ebook', files: ['Hyperion.epub'] },
          { part: 'audiobook', label: 'Audiobook', files: ['Hyperion (audio)'] },
        ],
      },
      'POST /api/problems/5/search': () => reply(200, { ...book, fix: 'search' }),
    });
    renderAt('/problems');
    const user = userEvent.setup();
    const row = (await screen.findByText('Hyperion (1999)')).closest('li');
    expect(within(row).queryByRole('button', { name: 'Pick a replacement' })).not.toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Search again' }));
    const sure = await within(row).findByRole('group', { name: 'Are you sure?' });
    expect(sure).toHaveTextContent('Pick which copy is bad.');
    expect(within(sure).getByRole('button', { name: 'Yes, delete and search' })).toBeDisabled();
    await user.click(within(sure).getByLabelText('Ebook: Hyperion.epub'));
    expect(sure).toHaveTextContent('Search for a new copy of Hyperion? This deletes Hyperion.epub from the server');
    await user.click(within(sure).getByRole('button', { name: 'Yes, delete and search' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/problems/5/search')).toEqual({ part: 'ebook' }));
  });

  it('reports a problem with one episode from the show page', async () => {
    const show = {
      kind: 'tv', title: 'Breaking Bad', tmdb_id: 1396, tvdb_id: 81189, state: 'available', genres: [], cast: [], crew: [],
      rating: null, seasons: [{ season_number: 1, state: 'available' }], overview: null, poster: null,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tv/1396': show,
      'GET /api/problems/types': problemTypes,
      'GET /api/problems/episodes?tvdb_id=81189': [
        { season: 1, episodes: [{ episode: 1, title: 'Pilot', has_file: true }, { episode: 2, title: 'Cat', has_file: false }] },
      ],
      'POST /api/problems': () => reply(201, { id: 9, status: 'open' }),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await fromMenu(user, 'Breaking Bad', 'Report a problem');
    await user.click(await screen.findByLabelText('No sound, or sound out of sync'));
    await user.selectOptions(await screen.findByLabelText('Season'), '1');
    const episode = screen.getByLabelText('Episode');
    expect(within(episode).getByText('2. Cat (not on the server)')).toBeInTheDocument();
    await user.selectOptions(episode, '1');
    await user.type(screen.getByLabelText(/When does it happen/), '12:30');
    await user.click(screen.getByRole('button', { name: 'Send report' }));
    expect(await screen.findByText('Thanks. An admin will look at it.')).toBeInTheDocument();
    // Focus goes back to the "…" button the form came from.
    expect(screen.getByRole('button', { name: 'More for Breaking Bad' })).toHaveFocus();
    expect(bodyOf(fetchMock, 'POST', '/api/problems')).toEqual({
      kind: 'tv', tvdb_id: 81189, type: 'sound', note: null, at: '12:30', season: 1, episode: 1,
    });
  });

  it('lets people take back an open report', async () => {
    let gone = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/problems?status=open': () => reply(200, gone ? [] : [report]),
      'DELETE /api/problems/3': () => {
        gone = true;
        return reply(204, null);
      },
    });
    renderAt('/problems');
    const user = userEvent.setup();
    expect(await screen.findByText('My problem reports')).toBeInTheDocument();
    expect(screen.queryByLabelText('Answer about The Matrix')).not.toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Take back' }));
    expect(await screen.findByText('No reports here.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/problems/3' && i.method === 'DELETE')).toBe(true);
  });

  it('shows webhook addresses and checks now', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const tracking = {
      minutes: 5,
      hooks: { radarr: '/api/hooks/radarr?token=abc', lidarr: '/api/hooks/lidarr?token=abc' },
      last: { radarr: { at: '2026-12-10T20:00:00+00:00', checked: 2, changed: 1, ready: 1, problems: [] } },
    };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'GET /api/settings/tracking': tracking,
      'POST /api/settings/tracking/check': { checked: 3, changed: 1, ready: 1, problems: [] },
    });
    renderAt('/settings/requests');
    const user = userEvent.setup();
    expect(await screen.findByLabelText('Radarr webhook address')).toHaveValue(
      `${window.location.origin}/api/hooks/radarr?token=abc`,
    );
    expect(screen.getByText(/Every 5 minutes/)).toBeInTheDocument();
    expect(screen.getByText(/Radarr: 2 checked at/)).toBeInTheDocument();
    // Lidarr's has its name and where to paste it, like the others.
    expect(screen.getByLabelText('Lidarr webhook address')).toHaveValue(
      `${window.location.origin}/api/hooks/lidarr?token=abc`,
    );
    expect(screen.getByText('Lidarr: not checked yet')).toBeInTheDocument();
    expect(screen.getByText(/^Lidarr: Settings, Connect, \+, Webhook/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Check now' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Checked 3 requests: 1 moved on, 1 ready.');
  });
});

describe('Page titles', () => {
  // DESIGN-RULES C2.2: every page has one visible h1 at 24 px, also when
  // it couldn't be loaded or isn't allowed.
  it.each([
    ['/title/movie/603', 'GET /api/title/movie/603'],
    ['/person/31', 'GET /api/person/31'],
  ])('%s that fails to load says so in its title, and tries again', async (path, route) => {
    let tries = 0;
    mockFetch({
      'GET /api/auth/status': status(kid),
      [route]: () => {
        tries += 1;
        return reply(502, { detail: "Couldn't reach TMDB." });
      },
    });
    renderAt(path);
    const title = await screen.findByRole('heading', { level: 1, name: "Couldn't load this page" });
    expect(title).toHaveClass('text-2xl');
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't reach TMDB.");
    await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(tries).toBe(2));
  });

  it('has one title when Settings is not allowed', async () => {
    mockFetch({ 'GET /api/auth/status': status(kid) });
    renderAt('/settings');
    expect(await screen.findByRole('heading', { level: 1, name: /^Only admins/ })).toHaveClass('text-2xl');
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
  });

  it('shows no loading shapes beside a list that failed to load', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': () => reply(500, { detail: 'database is locked' }),
      'GET /api/roles': ROLES_REPLY,
    });
    renderAt('/users');
    expect(await screen.findByText('database is locked')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it.each([
    ['/', 'Discover'],
    ['/search', 'Search'],
    ['/requests', 'My requests'],
    ['/approvals', 'Approvals'],
    ['/free-up', 'Free up space'],
    ['/problems', 'Problems'],
    ['/alerts', 'Alerts'],
    ['/account', 'My account'],
    ['/users', 'Users'],
    ['/settings', 'Settings'],
    ['/settings/connections', 'Settings'],
    ['/system/status', 'System'],
  ])('%s has one title, %s', async (path, name) => {
    mockFetch({ 'GET /api/auth/status': status(boss) });
    renderAt(path);
    const title = await screen.findByRole('heading', { level: 1, name });
    expect(title).toHaveClass('text-2xl');
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
  });
});

describe('Discover', () => {
  const rowsReply = {
    ready: true,
    rows: [
      {
        id: 'trending-movie', kind: 'movie', title: 'Trending movies', error: null,
        items: [
          { kind: 'movie', tmdb_id: 604, title: 'The Matrix Reloaded', year: 2003, poster: null, state: 'none' },
          { kind: 'movie', tmdb_id: 605, title: 'The Matrix Revolutions', year: 2003, poster: null, state: 'requested' },
        ],
      },
      {
        id: 'trending-tv', kind: 'tv', title: 'Trending TV', error: null,
        items: [{ kind: 'tv', tmdb_id: 1399, tvdb_id: 121361, title: 'Game of Thrones', year: 2011, poster: null, state: 'none' }],
      },
      { id: 'popular-tv', kind: 'tv', title: 'Popular TV', error: "Can't reach TMDB.", items: [] },
    ],
  };

  it('has a title, and grey rows while the rows load', async () => {
    let answer;
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': () => new Promise((done) => { answer = done; }),
      'GET /api/discover?kind=movie&row=popular': () => reply(200, { ready: true, rows: [] }),
    });
    renderAt('/');
    expect(await screen.findByRole('heading', { level: 1, name: 'Discover' })).toBeInTheDocument();
    // Popular answered (nothing in it); Trending is still on its way.
    await waitFor(() => expect(screen.getAllByTestId('grey-row')).toHaveLength(1));
    expect(screen.queryByText('Loading…', { selector: ':not(.sr-only)' })).not.toBeInTheDocument();
    answer(new Response(JSON.stringify({ ready: true, rows: [rowsReply.rows[0]] }), { headers: { 'Content-Type': 'application/json' } }));
    expect(await screen.findByRole('region', { name: 'Trending movies' })).toBeInTheDocument();
    expect(screen.queryByTestId('grey-row')).not.toBeInTheDocument();
  });

  it("keeps a row's error when the other row loads, with no grey row left", async () => {
    const popular = { ...rowsReply.rows[0], id: 'popular-movie', title: 'Popular movies' };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': () => reply(502, { detail: "Couldn't reach TMDB." }),
      'GET /api/discover?kind=movie&row=popular': () =>
        new Promise((done) => setTimeout(() => done(reply(200, { ready: true, rows: [popular] })), 20)),
    });
    renderAt('/');
    expect(await screen.findByRole('region', { name: popular.title })).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't reach TMDB.");
    expect(screen.queryByTestId('grey-row')).not.toBeInTheDocument();
  });

  it('requests a movie and picks seasons of a show from the rows', async () => {
    const only = (id) => ({ ready: true, rows: rowsReply.rows.filter((r) => r.id === id) });
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': only('trending-movie'),
      'GET /api/discover?kind=movie&row=popular': only('popular-movie'),
      'GET /api/discover?kind=tv&row=trending': only('trending-tv'),
      'GET /api/discover?kind=tv&row=popular': only('popular-tv'),
      'GET /api/search/tv/121361': {
        kind: 'tv', title: 'Game of Thrones', tvdb_id: 121361,
        seasons: [{ number: 1, state: 'available' }, { number: 2, state: 'none' }],
      },
      'POST /api/requests': (init) => {
        const body = JSON.parse(init.body);
        return reply(201, { id: 1, title: body.kind === 'tv' ? 'Game of Thrones' : 'The Matrix Reloaded', status: 'pending' });
      },
    });
    renderAt('/');
    const user = userEvent.setup();
    const trending = await screen.findByRole('region', { name: 'Trending movies' });
    expect(within(trending).getByText('Requested')).toBeInTheDocument();
    expect(within(trending).getAllByRole('button')).toHaveLength(1);
    expect(screen.queryByText(/Search for movies/)).not.toBeInTheDocument();
    // TMDB's logo with an "i"; its notice opens from there and lives under About.
    expect(screen.getByRole('img', { name: 'TMDB' })).toBeInTheDocument();
    expect(screen.queryByText(/otherwise approved by TMDB/)).not.toBeInTheDocument();
    const info = screen.getByRole('button', { name: 'Where this comes from' });
    expect(info).toHaveAttribute('aria-expanded', 'false');
    await user.click(info);
    expect(info).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('Trending and Popular come from TMDB.')).toBeInTheDocument();
    expect(
      screen.getByText('This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'About and credits' })).toHaveAttribute('href', '/account#about');
    await user.keyboard('{Escape}');
    expect(screen.queryByText(/otherwise approved by TMDB/)).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'TMDB' })).toHaveAttribute('src', '/tmdb.svg');
    await user.click(within(trending).getByRole('button', { name: 'Request The Matrix Reloaded' }));
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix Reloaded is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 604 });

    await user.click(screen.getByRole('tab', { name: 'TV' }));
    expect(await screen.findByText("Couldn't load this row: Can't reach TMDB.")).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Trending movies' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Pick seasons of Game of Thrones' }));
    expect(await screen.findByLabelText('Season 1')).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Request season' }));
    const posts = fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests' && i.method === 'POST');
    expect(JSON.parse(posts[1][1].body)).toEqual({ kind: 'tv', tvdb_id: 121361, seasons: [2] });
  });

  it('shows popular books and asks for a format', async () => {
    const book = {
      kind: 'book', provider: 'open_library', foreign_id: 'OL17930368W', title: 'Atomic Habits',
      author: 'James Clear', year: 2016, poster: null, state: 'none',
      formats: [{ format: 'ebook', state: 'none' }, { format: 'audiobook', state: 'requested' }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': { ready: false, rows: [] },
      'GET /api/discover?kind=movie&row=popular': { ready: false, rows: [] },
      'GET /api/discover?kind=book&row=trending': {
        ready: true, rows: [{ id: 'trending-book', kind: 'book', title: 'Trending books', error: null, items: [book] }],
      },
      'GET /api/discover?kind=book&row=popular': { ready: true, rows: [] },
      'POST /api/requests': () => reply(201, { id: 3, title: 'Atomic Habits', status: 'pending' }),
    });
    renderAt('/');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('tab', { name: 'Books' }));
    const row = await screen.findByRole('region', { name: 'Trending books' });
    expect(within(row).getByText('James Clear')).toBeInTheDocument();
    expect(screen.getByText('Trending and Popular books come from Open Library.')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'TMDB' })).not.toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Pick formats of Atomic Habits' }));
    expect(screen.getByRole('radio', { name: 'Audiobook of Atomic Habits' })).toBeDisabled();
    expect(screen.getByRole('radio', { name: 'Ebook of Atomic Habits' })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Request Atomic Habits' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Atomic Habits is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'book', provider: 'open_library', foreign_id: 'OL17930368W', formats: ['ebook'],
    });
  });

  it('shows popular albums from ListenBrainz and asks for one', async () => {
    const album = (foreign_id, title, extra = {}) => ({
      kind: 'music', scope: 'album', provider: 'musicbrainz', foreign_id, title, artist: 'Mira Holt',
      year: null, poster: null, state: 'none', tracks_have: 0, tracks_total: 0, ...extra,
    });
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': { ready: false, rows: [] },
      'GET /api/discover?kind=movie&row=popular': { ready: false, rows: [] },
      'GET /api/discover?kind=music&row=popular': {
        ready: true,
        rows: [{
          id: 'popular-music', kind: 'music', title: 'Popular albums', error: null,
          items: [
            album('b2000000-0000-4000-8000-000000000005', 'Glass'),
            album('b2000000-0000-4000-8000-000000000002', 'The Drowned Bell',
              { artist: 'The Lantern Keepers', state: 'partial', tracks_have: 3, tracks_total: 12 }),
          ],
        }],
      },
      'POST /api/requests': () => reply(201, { id: 4, title: 'Glass', status: 'pending' }),
    });
    renderAt('/');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('tab', { name: 'Music' }));
    const row = await screen.findByRole('region', { name: 'Popular albums' });
    expect(within(row).getByText('Mira Holt')).toBeInTheDocument();
    expect(within(row).getByText('The Lantern Keepers · 3 of 12 tracks')).toBeInTheDocument();
    expect(within(row).getByRole('link', { name: 'Glass' })).toHaveAttribute('href', '/music/album/b2000000-0000-4000-8000-000000000005');
    expect(screen.getByText('Popular albums come from ListenBrainz: the most played last week.')).toBeInTheDocument();
    // Music asks for one row only: there's no Trending albums.
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/discover?kind=music&row=trending')).toBe(false);
    await user.click(within(row).getByRole('button', { name: 'Request Glass' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Glass is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'music', foreign_id: 'b2000000-0000-4000-8000-000000000005' });
  });

  it('says when popular albums are off, or not in yet', async () => {
    let music = { ready: true, off: true, rows: [] };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': { ready: false, rows: [] },
      'GET /api/discover?kind=movie&row=popular': { ready: false, rows: [] },
      'GET /api/discover?kind=book&row=trending': { ready: false, rows: [] },
      'GET /api/discover?kind=book&row=popular': { ready: false, rows: [] },
      'GET /api/discover?kind=music&row=popular': () => reply(200, music),
    });
    renderAt('/');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('tab', { name: 'Music' }));
    expect(await screen.findByText('Popular albums are turned off on this server.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Popular albums' })).toBeNull();
    music = { ready: true, rows: [] };
    await user.click(screen.getByRole('tab', { name: 'Books' }));
    await user.click(screen.getByRole('tab', { name: 'Music' }));
    const none = await screen.findByText("No popular albums right now: ListenBrainz hasn't sent a list. You can still search for any album or artist.");
    // One line, and the way to search.
    expect(within(none.parentElement).getByRole('link', { name: 'Search' })).toHaveAttribute('href', '/search');
  });

  it('offers Notify me on a movie someone else asked for', async () => {
    const theirs = { kind: 'movie', tmdb_id: 605, title: 'The Matrix Revolutions', year: 2003, poster: null,
      state: 'requested', joinable: true, mine: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      // An older server sends both rows whichever is asked for.
      'GET /api/discover?kind=movie&row=trending': {
        ready: true, rows: [{ id: 'trending-movie', kind: 'movie', title: 'Trending movies', error: null, items: [theirs] }],
      },
      'GET /api/discover?kind=movie&row=popular': {
        ready: true, rows: [{ id: 'trending-movie', kind: 'movie', title: 'Trending movies', error: null, items: [theirs] }],
      },
      'POST /api/requests': () => reply(201, { id: 9, title: 'The Matrix Revolutions', status: 'pending', joined: true }),
    });
    renderAt('/');
    const user = userEvent.setup();
    const row = await screen.findByRole('region', { name: 'Trending movies' });
    expect(within(row).getByText('2003 · Requested')).toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Notify me about The Matrix Revolutions' }));
    expect(await screen.findByRole('status')).toHaveTextContent(
      "You're on the list for The Matrix Revolutions. You'll be told when it's ready.",
    );
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 605 });
  });

  it('tells an admin to add a TMDB key', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/discover?kind=movie&row=trending': { ready: false, rows: [] },
      'GET /api/discover?kind=movie&row=popular': { ready: false, rows: [] },
    });
    renderAt('/');
    expect(await screen.findByText(/Add a free TMDB key on the Settings page/)).toBeInTheDocument();
  });

  it('shows the first row before the second is ready', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': { ready: true, rows: [rowsReply.rows[0]] },
      'GET /api/discover?kind=movie&row=popular': () => new Promise(() => {}),
    });
    renderAt('/');
    const trending = await screen.findByRole('region', { name: 'Trending movies' });
    expect(within(trending).getByRole('button', { name: 'Request The Matrix Reloaded' })).toBeInTheDocument();
    expect(screen.getAllByRole('region')).toHaveLength(1);
  });

  it('saves the TMDB key without showing it again', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'POST /api/settings/tmdb/test': { ok: true, detail: 'TMDB took the key.' },
      'PUT /api/settings/tmdb': { key_set: true },
      'DELETE /api/settings/tmdb': { key_set: false },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up TMDB' }));
    const setUp = screen.getByRole('dialog', { name: 'Set up TMDB' });
    expect(within(setUp).getByLabelText('TMDB key')).toHaveFocus();
    await user.type(within(setUp).getByLabelText('TMDB key'), 'tttttttttttttttt');
    // Test tries the typed key and keeps nothing.
    await user.click(within(setUp).getByRole('button', { name: 'Test' }));
    expect(await within(setUp).findByText('TMDB took the key.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/tmdb/test')).toEqual({ key: 'tttttttttttttttt' });
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
    await user.click(within(setUp).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Key saved')).toBeInTheDocument();
    expect(screen.getByText('Saved. Discover now shows Trending and Popular.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/tmdb')).toEqual({ key: 'tttttttttttttttt' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit TMDB' }));
    const editing = screen.getByRole('dialog', { name: 'Edit TMDB' });
    expect(within(editing).getByLabelText('TMDB key')).toHaveValue('');
    // Remove is red, far left in the window, and asks first.
    await user.click(within(editing).getByRole('button', { name: 'Remove' }));
    const sure = screen.getByRole('alertdialog', { name: 'Remove the TMDB key?' });
    await user.click(within(sure).getByRole('button', { name: 'Remove' }));
    expect(await screen.findByText('The TMDB key is removed.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Set up TMDB' })).toBeInTheDocument();
  });

  it('gives anime its own Sonarr folder and profile', async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { sonarr: { ...none, anime_root_folder: null, anime_quality_profile_id: null } },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'POST /api/settings/services/sonarr/test': {
        version: '4.0.0',
        root_folders: [{ path: '/tv', free_space: 1 }, { path: '/anime', free_space: 1 }],
        quality_profiles: [{ id: 4, name: 'HD-1080p' }, { id: 7, name: 'Space saver' }],
      },
      'PUT /api/settings/services/sonarr': { url: 'http://192.168.1.10:8989', root_folder: '/tv', ready: true },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up Sonarr' }));
    await user.type(screen.getByLabelText('Sonarr address'), 'http://192.168.1.10:8989');
    await user.type(screen.getByLabelText('Sonarr API key'), 'pasted-key');
    await user.click(screen.getByRole('button', { name: 'Test' }));
    await user.selectOptions(await screen.findByLabelText('Sonarr anime folder'), '/anime');
    await user.selectOptions(screen.getByLabelText('Sonarr anime quality profile'), '7');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/sonarr')).toEqual({
      url: 'http://192.168.1.10:8989', api_key: 'pasted-key', root_folder: '/tv', quality_profile_id: 4,
      anime_root_folder: '/anime', anime_quality_profile_id: 7, anime_tags: [], tags: [], tag_requester: false,
    });
  });

  it('gives anime its own Radarr folder, profile and tags', async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: { ...none, anime_root_folder: null, anime_quality_profile_id: null, anime_tags: [] } },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'POST /api/settings/services/radarr/test': {
        version: '5.0.0',
        root_folders: [{ path: '/movies', free_space: 1 }, { path: '/anime-movies', free_space: 1 }],
        quality_profiles: [{ id: 4, name: 'HD-1080p' }, { id: 7, name: 'Space saver' }],
      },
      'PUT /api/settings/services/radarr': {
        url: 'http://192.168.1.10:7878', root_folder: '/movies', quality_profile_id: 4, quality_profile_name: 'HD-1080p',
        anime_root_folder: '/anime-movies', anime_quality_profile_id: 7, anime_quality_profile_name: 'Space saver',
        anime_tags: ['anime'], tags: [], api_key_set: true, ready: true,
      },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up Radarr' }));
    await user.type(screen.getByLabelText('Radarr address'), 'http://192.168.1.10:7878');
    await user.type(screen.getByLabelText('Radarr API key'), 'pasted-key');
    await user.click(screen.getByRole('button', { name: 'Test' }));
    const folder = await screen.findByLabelText('Radarr anime folder');
    expect(within(folder).getByRole('option', { name: 'Same as other movies' })).toBeInTheDocument();
    await user.selectOptions(folder, '/anime-movies');
    await user.selectOptions(screen.getByLabelText('Radarr anime quality profile'), '7');
    await user.type(screen.getByLabelText('Radarr anime tags'), 'Anime');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/radarr')).toMatchObject({
      anime_root_folder: '/anime-movies', anime_quality_profile_id: 7, anime_tags: ['Anime'],
    });
    // Saved, the card says where anime goes.
    expect(await screen.findByText('/anime-movies')).toBeInTheDocument();
    expect(screen.getByText('Anime tags')).toBeInTheDocument();
  });

  it('shows Popular anime when the server sends it', async () => {
    const row = (id, title, items) => ({ id, kind: id.split('-')[1], title, items, error: null });
    const item = { kind: 'movie', tmdb_id: 604, title: 'A Ghost in the Shell', year: 1995, poster: null, overview: '', state: 'none', mine: false, joinable: false, badge: null, request_ids: [], play: null };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': { ready: true, rows: [row('trending-movie', 'Trending movies', [])] },
      'GET /api/discover?kind=movie&row=popular': { ready: true, rows: [] },
      'GET /api/discover?kind=movie&row=anime': { ready: true, rows: [row('anime-movie', 'Popular anime movies', [item])] },
    });
    renderAt('/');
    const anime = await screen.findByRole('region', { name: 'Popular anime movies' });
    expect(within(anime).getAllByText('A Ghost in the Shell').length).toBeGreaterThan(0);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('Alerts', () => {
  const ready = {
    id: 7, event: 'request_ready', title: 'Ready: The Matrix (1999)', body: "It's ready to watch.",
    link: '/requests', poster: null, created_at: '2026-12-10T20:00:00+00:00', read: false,
  };

  it('shows the unread count and marks alerts read when opened', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 1 },
      'GET /api/alerts': { unread: 1, alerts: [ready] },
      'POST /api/alerts/read': { unread: 0 },
    });
    renderAt('/alerts');
    expect(await screen.findByRole('link', { name: 'Ready: The Matrix (1999)' })).toHaveAttribute('href', '/requests');
    expect(screen.getByText(/· New/)).toBeInTheDocument();
    expect(screen.getByText("It's ready to watch.")).toBeInTheDocument();
    await vi.waitFor(() => expect(screen.queryByLabelText('1 new')).not.toBeInTheDocument());
    expect(bodyOf(fetchMock, 'POST', '/api/alerts/read')).toEqual({});
  });

  it('clears all alerts after asking, and greys out Clear all when there are none', async () => {
    const older = { ...ready, id: 6, title: 'Approved: Dune (2021)', read: true };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/alerts': { unread: 0, alerts: [ready, older].map((a) => ({ ...a, read: true })) },
      'POST /api/alerts/clear': { cleared: 2, unread: 0 },
    });
    renderAt('/alerts');
    const user = userEvent.setup();
    await screen.findByRole('link', { name: 'Ready: The Matrix (1999)' });
    await user.click(screen.getByRole('button', { name: 'Clear all' }));
    expect(screen.getByText(/Clear all 2 alerts\? This can't be undone\./)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/alerts/clear')).toBe(false);
    expect(screen.getByRole('link', { name: 'Approved: Dune (2021)' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Clear all' }));
    await user.click(screen.getByRole('button', { name: 'Clear' }));
    expect(await screen.findByText('No alerts.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Approved: Dune (2021)' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear all' })).toBeDisabled();
  });

  it('picks a built-in profile picture or uploads a photo', async () => {
    let me = { ...kid, avatar: null };
    const fetchMock = mockFetch({
      'GET /api/auth/status': () => reply(200, status(me)),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': { email: null, email_alerts: false, email_events: [], email_ready: false, choices: [] },
      'PUT /api/account/picture': (init) => {
        me = { ...me, avatar: JSON.parse(init.body).picture ? { picture: 'fox' } : null };
        return reply(200, me);
      },
      'POST /api/account/photo': () => {
        me = { ...me, avatar: { photo: '/api/account/photo/2?v=1' } };
        return reply(200, me);
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    const fox = await screen.findByRole('button', { name: 'Fox' });
    expect(fox).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByRole('button', { name: 'Remove picture' })).not.toBeInTheDocument();
    await user.click(fox);
    expect(bodyOf(fetchMock, 'PUT', '/api/account/picture')).toEqual({ picture: 'fox' });
    expect(await screen.findByRole('button', { name: 'Fox' })).toHaveAttribute('aria-pressed', 'true');
    // The sidebar shows the picture next to the name, and never needs the name for it.
    expect(screen.getAllByText('🦊').length).toBeGreaterThan(1);

    const photo = new File(['png bytes'], 'me.png', { type: 'image/png' });
    await user.upload(screen.getByLabelText('Photo to upload'), photo);
    const call = fetchMock.mock.calls.find(([u, i]) => u === '/api/account/photo' && i?.method === 'POST');
    expect(call[1].body).toBe(photo);
    expect(call[1].headers['Content-Type']).toBe('image/png');
    expect(await screen.findByRole('img', { name: 'Your profile picture' })).toHaveAttribute(
      'src',
      '/api/account/photo/2?v=1',
    );
    await user.click(screen.getByRole('button', { name: 'Remove picture' }));
    expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/account/picture' && i?.method === 'PUT')).toHaveLength(2);
    expect(await screen.findByRole('button', { name: 'Fox' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('saves my email and which alerts to email', async () => {
    const prefs = {
      email: null, email_alerts: false, email_events: ['request_approved', 'request_ready'], email_ready: false,
      choices: [
        { event: 'request_approved', label: 'My request was approved' },
        { event: 'request_ready', label: 'My request is ready' },
      ],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 2 },
      'GET /api/account/alerts': prefs,
      'PUT /api/account/alerts': { ...prefs, email: 'kid@example.test', email_alerts: true, email_events: ['request_ready'] },
      'POST /api/account/alerts/test': { inbox: 'sent', email: "The mail account isn't set up yet (Settings, Email)." },
    });
    renderAt('/account');
    const user = userEvent.setup();
    // The unread count shows on the account menu's picture.
    expect(await screen.findByRole('button', { name: 'Account menu, 2 new alerts' })).toBeInTheDocument();
    await user.type(await screen.findByLabelText('My email address'), 'kid@example.test');
    expect(screen.queryByLabelText('My request was approved')).not.toBeInTheDocument();
    await user.click(screen.getByLabelText('Email me my alerts'));
    expect(screen.getByText(/An admin still has to set up email/)).toBeInTheDocument();
    expect(screen.getByLabelText('My request is ready')).toBeChecked();
    await user.click(screen.getByLabelText('My request was approved'));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.');
    expect(bodyOf(fetchMock, 'PUT', '/api/account/alerts')).toEqual({
      email: 'kid@example.test', email_alerts: true, email_events: ['request_ready'], push_events: [],
    });
    expect(screen.getByLabelText('My request was approved')).not.toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Send me a test' }));
    expect(
      await screen.findByText(
        "Test sent. Alerts page: sent. Email: The mail account isn't set up yet (Settings, Email). " +
          'Phone: not turned on. Browser: not turned on.',
      ),
    ).toBeInTheDocument();
    // happy-dom can't show notifications, so it says so.
    expect(screen.getByText(/This browser can't show Requestarr's alerts/)).toBeInTheDocument();
  });

  it('picks the alerts phones and browsers get', async () => {
    const prefs = {
      email: null, email_alerts: false, email_events: [], email_ready: false, push_devices: 1, browsers: 2,
      push_events: ['request_ready'],
      choices: [
        { event: 'request_approved', label: 'My request was approved' },
        { event: 'request_ready', label: 'My request is ready' },
      ],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'PUT /api/account/alerts': { ...prefs, push_events: ['request_approved', 'request_ready'] },
    });
    renderAt('/account');
    const user = userEvent.setup();
    expect(await screen.findByText('1 phone and 2 browsers get your alerts.')).toBeInTheDocument();
    const group = screen.getByRole('group', { name: 'On my phone and in browsers, tell me when' });
    expect(within(group).getByLabelText('My request is ready')).toBeChecked();
    await user.click(within(group).getByLabelText('My request was approved'));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.');
    expect(bodyOf(fetchMock, 'PUT', '/api/account/alerts').push_events).toEqual(['request_ready', 'request_approved']);
  });

  it('sets up email from a provider list and keeps the password hidden', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'PUT /api/settings/alerts': {
        ...ALERT_SETTINGS, smtp_provider: 'gmail', smtp_host: 'smtp.gmail.com', smtp_username: 'requests@example.com',
        smtp_from: 'requests@example.com', smtp_from_name: 'Our Requests', smtp_password_set: true, email_ready: true,
      },
      'POST /api/settings/alerts/test': { sent: true },
    });
    renderAt('/settings/email');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up email' }));
    const setUp = screen.getByRole('dialog', { name: 'Set up email' });
    const pick = within(setUp).getByLabelText('Mail provider');
    expect(pick).toHaveFocus();
    expect(within(setUp).getByRole('button', { name: 'Save' })).toBeDisabled();

    // Outlook.com can't be used, and says so.
    await user.selectOptions(pick, 'outlook');
    expect(screen.getByText(/Outlook.com can't send Requestarr's alerts/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Send from this address')).not.toBeInTheDocument();
    expect(within(setUp).getByRole('button', { name: 'Save' })).toBeDisabled();
    // "Other" asks for the server; a sending service asks for its login.
    await user.selectOptions(pick, 'other');
    expect(screen.getByLabelText('Mail server')).toBeInTheDocument();
    await user.selectOptions(pick, 'brevo');
    expect(screen.getByLabelText('SMTP login from Brevo')).toBeInTheDocument();
    expect(screen.queryByLabelText('Mail server')).not.toBeInTheDocument();

    await user.selectOptions(pick, 'gmail');
    expect(screen.getByRole('link', { name: "Gmail's help page" })).toHaveAttribute(
      'href', 'https://support.google.com/accounts/answer/185833',
    );
    expect(screen.queryByLabelText('SMTP login from Gmail')).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('Send from this address'), 'requests@example.com');
    await user.type(screen.getByLabelText('Name emails show'), 'Our Requests');
    await user.type(screen.getByLabelText('Mail password or key'), 'app-password');
    // Test sends a test email with what's typed, before Save; Enter in the
    // test box does the same (never Save).
    await user.type(within(setUp).getByLabelText('Test email address'), 'me@example.test{Enter}');
    expect(await within(setUp).findByText('Test email sent. Check that inbox (and its spam folder).')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
    await user.click(within(setUp).getByRole('button', { name: 'Test' }));
    await vi.waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => u === '/api/settings/alerts/test')).toHaveLength(2));
    const typed = {
      smtp_provider: 'gmail', public_url: '', smtp_host: '', smtp_port: null, smtp_security: 'starttls',
      smtp_username: '', smtp_from: 'requests@example.com', smtp_from_name: 'Our Requests', smtp_password: 'app-password',
    };
    expect(bodyOf(fetchMock, 'POST', '/api/settings/alerts/test')).toEqual({ to: 'me@example.test', settings: typed });
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
    await user.click(within(setUp).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved. Send a test email to check it.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/alerts')).toEqual(typed);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // Saved, it reads back without the password, and changes only after Edit.
    expect(screen.queryByLabelText('Mail password or key')).not.toBeInTheDocument();
    expect(screen.getByText('Our Requests <requests@example.com>')).toBeInTheDocument();
    expect(screen.getByText('Gmail')).toBeInTheDocument();
    expect(screen.queryByText('app-password')).not.toBeInTheDocument();
    expect(screen.getByText('Saved (hidden)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Email' }));
    const editing = screen.getByRole('dialog', { name: 'Edit email' });
    expect(within(editing).getByLabelText('Mail provider')).toHaveFocus();
    expect(within(editing).getByLabelText('Mail password or key')).toHaveValue('');
    expect(within(editing).getByLabelText('Mail password or key')).toHaveAttribute('placeholder', 'Saved (paste a new one to change it)');
    expect(within(editing).getByRole('button', { name: 'Stop sending email' })).toBeInTheDocument();
    await user.click(within(editing).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    // The card's own test uses what's saved, to the address typed before.
    fetchMock.mockClear();
    expect(screen.getByLabelText('Test email address')).toHaveValue('me@example.test');
    await user.click(screen.getByRole('button', { name: 'Send test email' }));
    expect(await screen.findByText('Test email sent. Check that inbox (and its spam folder).')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/alerts/test')).toEqual({ to: 'me@example.test' });
  });
});

describe('Profiles copied from Ombi', () => {
  it('marks them and sets a first password', async () => {
    let answer;
    const limits = { movie: null, tv: null, book: null, game: null };
    const copied = {
      id: 5, username: 'kiddo', display_name: 'Kid', role: 'user', is_admin: false, is_active: true,
      must_change_password: true, has_password: false, auto_approve: false, limits,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': [{ ...boss, role: 'admin', is_active: true, has_password: true, auto_approve: false, limits }, copied],
      'GET /api/roles': ROLES_REPLY,
      // Answers when the test says, so it can look while the save is running.
      'POST /api/users/5/password': () => new Promise((resolve) => {
        answer = () => resolve(reply(200, { ...copied, has_password: true }));
      }),
    });
    renderAt('/users');
    const user = userEvent.setup();
    const onlyThese = await screen.findByLabelText('1 needs a first password: show only these');
    expect(screen.getByText(/· needs a first password/)).toBeInTheDocument();
    const list = screen.getByRole('list', { name: 'Users' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(2);
    await user.click(onlyThese);
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Set first password' }));
    await user.type(screen.getByLabelText('Temporary password for kiddo'), 'first password 1');
    // A double click saves once: Save waits while the first one runs.
    const save = screen.getByRole('button', { name: 'Save' });
    await user.dblClick(save);
    expect(save).toBeDisabled();
    answer();
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/users/5/password')).toEqual({ password: 'first password 1' }));
    expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/users/5/password' && i?.method === 'POST')).toHaveLength(1);
  });
});

const ombiJob = (dry) => ({
  id: 1, dry_run: dry, state: 'running', step: 'Starting', done: 0, total: 0,
  started_at: '2026-12-11T05:40:00+00:00', seconds: 0, result: null, error: null,
});

describe('Import from Ombi', () => {
  it('follows a run in the background until it ends', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    let asked = 0;
    const result = {
      dry_run: true, lines: ['Trial run: nothing was saved.', 'Requests: 400 movies, 200 shows'],
      new_profiles: 0, movies: 400, shows: 200,
    };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: 'http://192.168.1.10:3579', api_key_set: true },
      'GET /api/settings/apps': [],
      'GET /api/settings/ombi/import': () => {
        asked += 1;
        if (asked === 1) return reply(200, null);
        if (asked === 2) {
          return reply(200, { ...ombiJob(true), step: 'Checking movies in Radarr', done: 120, total: 400, seconds: 3 });
        }
        return reply(200, { ...ombiJob(true), state: 'done', step: 'Finishing', seconds: 6, result });
      },
      'POST /api/settings/ombi/import': () => reply(202, ombiJob(true)),
    });
    renderAt('/settings/ombi');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Trial run' }));
    expect(await screen.findByLabelText('How the run is going')).toHaveTextContent('Trial run: Starting');
    expect(screen.getByRole('button', { name: 'Trial run' })).toBeDisabled();
    expect(
      await screen.findByText(/Checking movies in Radarr \(120 of 400\)/, {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(
      await screen.findByLabelText('What the copy found', {}, { timeout: 3000 }),
    ).toHaveTextContent('Requests: 400 movies, 200 shows');
    expect(screen.queryByLabelText('How the run is going')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy now' })).toBeEnabled();
  }, 10000);

  it('checks Ombi, does a trial run, then copies', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'POST /api/settings/ombi/test': { users: 4 },
      'PUT /api/settings/ombi': { url: 'http://192.168.1.10:3579', api_key_set: true, users: 4 },
      'GET /api/settings/ombi/import': null,
      'POST /api/settings/ombi/import': (init) => {
        const dry = JSON.parse(init.body).dry_run;
        const lines = dry
          ? ['Trial run: nothing was saved.', 'New users: 3 (kiddo, mom, olduser)', 'Requests: 3 movies, 2 shows']
          : ['Copied from Ombi.', 'New users: 3 (kiddo, mom, olduser)', 'Requests: 3 movies, 2 shows'];
        const result = { dry_run: dry, lines, new_profiles: 3, movies: 3, shows: 2 };
        return reply(202, { ...ombiJob(dry), state: 'done', step: 'Finishing', result });
      },
    });
    renderAt('/settings/ombi');
    const user = userEvent.setup();
    expect(screen.queryByRole('button', { name: 'Trial run' })).not.toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Set up Ombi' }));
    const setUp = screen.getByRole('dialog', { name: 'Set up Ombi' });
    await user.type(within(setUp).getByLabelText('Ombi address'), 'http://192.168.1.10:3579');
    await user.type(within(setUp).getByLabelText('Ombi API key'), 'ombi-key-123');
    // Test checks what's typed; nothing is kept.
    await user.click(within(setUp).getByRole('button', { name: 'Test' }));
    expect(await within(setUp).findByText('Ombi answers. It has 4 users.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/ombi/test')).toEqual({ url: 'http://192.168.1.10:3579', api_key: 'ombi-key-123' });
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(false);
    await user.click(within(setUp).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Connected. Ombi has 4 users. Do a trial run next.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/ombi')).toEqual({ url: 'http://192.168.1.10:3579', api_key: 'ombi-key-123' });
    // Connected, the address and key read back and change only after Edit.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Ombi API key')).not.toBeInTheDocument();
    expect(screen.getByText('Saved (hidden)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit Import from Ombi' })).toBeInTheDocument();

    // Copying waits for a trial run.
    expect(screen.getByRole('button', { name: 'Copy now' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Trial run' }));
    expect(await screen.findByLabelText('What the copy found')).toHaveTextContent('Trial run: nothing was saved.');
    await user.click(screen.getByRole('button', { name: 'Copy now' }));
    expect(await screen.findByText('Copied.')).toBeInTheDocument();
    expect(screen.getByLabelText('What the copy found')).toHaveTextContent('Copied from Ombi.');
    expect(screen.getByRole('link', { name: 'set a first password' })).toHaveAttribute('href', '/users');
    const runs = fetchMock.mock.calls
      .filter(([u, i]) => u === '/api/settings/ombi/import' && i && i.method === 'POST')
      .map(([, i]) => JSON.parse(i.body));
    expect(runs).toEqual([{ dry_run: true }, { dry_run: false }]);
  });
});

describe('Import from Overseerr, Jellyseerr or Seerr', () => {
  it('connects to Seerr and copies from it, with its own words and address', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/seerr': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'PUT /api/settings/seerr': { url: 'http://192.168.1.10:5055', api_key_set: true, users: 1 },
      'GET /api/settings/seerr/import': null,
      'GET /api/settings/seerr/matches': { matches: {}, profiles: [] },
      'POST /api/settings/seerr/import': (init) => {
        const dry = JSON.parse(init.body).dry_run;
        const lines = [dry ? 'Trial run: nothing was saved.' : 'Copied from Seerr.', 'Requests: 2 movies, 1 shows'];
        const users = [{ ombi_id: 'seerr:1', ombi_name: 'plex1', admin: true, profile_id: null, profile_name: 'plex1', how: 'new' }];
        return reply(202, { ...ombiJob(dry), state: 'done', step: 'Finishing', result: { dry_run: dry, lines, users } });
      },
    });
    renderAt('/settings/seerr');
    const user = userEvent.setup();
    expect(await screen.findByRole('heading', { name: 'Import from Overseerr, Jellyseerr or Seerr' })).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Set up Seerr' }));
    expect(screen.getByLabelText('Seerr address')).toHaveAttribute('placeholder', 'http://192.168.1.10:5055');
    await user.type(screen.getByLabelText('Seerr address'), 'http://192.168.1.10:5055');
    await user.type(screen.getByLabelText('Seerr API key'), 'seerr-key-123');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Connected. Seerr has 1 user. Do a trial run next.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/seerr')).toEqual({ url: 'http://192.168.1.10:5055', api_key: 'seerr-key-123' });
    await user.click(screen.getByRole('button', { name: 'Trial run' }));
    expect(await screen.findByText('plex1 (Seerr admin)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Copy now' }));
    expect(await screen.findByText('Copied.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'set a first password' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith('/api/settings/ombi/import'))).toBe(false);
  });
});

describe("Who's who after a trial run", () => {
  it('sends an Ombi user to a profile already here', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const profiles = [{ id: 1, username: 'Riley', role: 'admin' }];
    let saved = {};
    const result = {
      dry_run: true,
      lines: ['Trial run: nothing was saved.', 'New users: 2 (Morgan, kiddo)'],
      new_profiles: 2, movies: 3, shows: 0,
      users: [
        { ombi_id: 'u-m', ombi_name: 'Morgan', admin: true, profile_id: null, profile_name: 'Morgan', how: 'new' },
        { ombi_id: 'u-c', ombi_name: 'Riley', admin: false, profile_id: 1, profile_name: 'Riley', how: 'same name' },
      ],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: 'http://192.168.1.10:3579', api_key_set: true },
      'GET /api/settings/apps': [],
      'GET /api/settings/ombi/import': null,
      'GET /api/settings/ombi/matches': () => reply(200, { matches: saved, profiles }),
      'PUT /api/settings/ombi/matches': (init) => {
        saved = JSON.parse(init.body).matches;
        return reply(200, { matches: saved, profiles });
      },
      'POST /api/settings/ombi/import': () => reply(202, { ...ombiJob(true), state: 'done', step: 'Finishing', result }),
    });
    renderAt('/settings/ombi');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Trial run' }));
    const who = await screen.findByLabelText("Who's who");
    const morgan = within(who).getByLabelText('User for Morgan');
    expect(morgan).toHaveValue('0');
    expect(within(who).getByText(/Morgan \(Ombi admin\)/)).toBeInTheDocument();
    expect(within(who).getByLabelText('User for Riley')).toHaveValue('1');
    expect(screen.getByRole('button', { name: 'Copy now' })).toBeEnabled();

    await user.selectOptions(morgan, 'Riley (already here)');
    expect(await screen.findByText('Saved. Do a trial run again to check it before copying.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/ombi/matches')).toEqual({ matches: { 'u-m': 1 } });
    expect(within(who).getByLabelText('User for Morgan')).toHaveValue('1');
    // The totals changed, so copying waits for another trial run.
    expect(screen.getByRole('button', { name: 'Copy now' })).toBeDisabled();
  });
});

describe('Export my data', () => {
  it('is one download on My account, and Delete says to export first', async () => {
    const prefs = { email: null, email_alerts: false, email_events: [], choices: [], email_ready: false };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
    });
    renderAt('/account');
    const link = await screen.findByRole('link', { name: 'Export my data' });
    expect(link).toHaveAttribute('href', '/api/account/export');
    expect(link).toHaveAttribute('download');
    expect(screen.getByText(/Export your data first if you want a copy/)).toBeInTheDocument();
  });
});

describe('My account while its cards load', () => {
  // Lighthouse: nothing may move while the cards that load late come in, so
  // they're hidden until they've all answered, then show together. The cards
  // that need nothing from the server show at once, above them.
  it('shows the ready cards at once and the late ones together once they have answered', async () => {
    const prefs = { email: null, email_alerts: false, email_events: [], choices: [], email_ready: false };
    let answer;
    const limits = new Promise((resolve) => {
      answer = resolve;
    });
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/requests/limits': () => limits,
    });
    const { container } = renderAt('/account');
    await screen.findByRole('heading', { level: 1, name: 'My account' });
    const cards = () => container.querySelector('.grid[aria-busy]');
    await waitFor(() => expect(cards()).toHaveAttribute('aria-busy', 'true'));
    expect(cards()).toHaveClass('invisible');
    // Picture, look, password and My data show straight away, first, outside the hidden part.
    const ready = ['Profile picture', 'Appearance', /password/, 'My data'].map((name) =>
      screen.getByRole('heading', { level: 2, name }),
    );
    for (const heading of ready) {
      expect(cards().contains(heading)).toBe(false);
      expect(heading.closest('.invisible')).toBeNull();
      expect(heading.compareDocumentPosition(cards()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    answer(reply(200, []));
    await waitFor(() => expect(cards()).toHaveAttribute('aria-busy', 'false'));
    expect(cards()).not.toHaveClass('invisible');
  });

  it('goes to About (/account#about) only once the cards above it show', async () => {
    let answer;
    const limits = new Promise((resolve) => {
      answer = resolve;
    });
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/requests/limits': () => limits,
    });
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll; // jsdom has none
    const { container } = renderAt('/account#about');
    await screen.findByRole('region', { name: 'About' });
    const cards = () => container.querySelector('.grid[aria-busy]');
    await waitFor(() => expect(cards()).toHaveAttribute('aria-busy', 'true'));
    expect(scroll).not.toHaveBeenCalled();
    answer(reply(200, []));
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    expect(cards()).toHaveAttribute('aria-busy', 'false');
  });

  it("doesn't wait more than a few seconds for a slow card", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      mockFetch({
        'GET /api/auth/status': status(kid),
        'GET /api/alerts/count': { unread: 0 },
        'GET /api/requests/limits': () => new Promise(() => {}),
      });
      const { container } = renderAt('/account');
      await screen.findByRole('heading', { level: 1, name: 'My account' });
      const cards = () => container.querySelector('.grid[aria-busy]');
      expect(cards()).toHaveAttribute('aria-busy', 'true');
      await act(() => vi.advanceTimersByTimeAsync(3000));
      expect(cards()).toHaveAttribute('aria-busy', 'true');
      await act(() => vi.advanceTimersByTimeAsync(1100));
      expect(cards()).toHaveAttribute('aria-busy', 'false');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('Delete my account', () => {
  it('asks for the password, deletes and signs out', async () => {
    let deleted = false;
    const prefs = { email: null, email_alerts: false, email_events: [], choices: [], email_ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': () => reply(200, status(deleted ? null : kid)),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'POST /api/account/delete': () => {
        deleted = true;
        return reply(200, { ok: true });
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Delete my account…' }));
    await user.type(screen.getByLabelText('Password to delete my account'), 'first password 1');
    await user.click(screen.getByRole('button', { name: 'Delete for good' }));
    await user.click(within(screen.getByRole('alertdialog', { name: 'Delete your account?' })).getByRole('button', { name: 'Delete my account' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/account/delete')).toEqual({ password: 'first password 1' });
    expect(screen.getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy?lang=en');
  });
});

describe('Title and people pages', () => {
  const movie = {
    kind: 'movie', tmdb_id: 603, title: 'The Matrix', original_title: null, year: 1999, date: '1999-03-30',
    tagline: 'Welcome to the Real World.', overview: 'A hacker learns what the world really is.',
    poster: null, backdrop: null, genres: ['Action', 'Science Fiction'], rating: 8.2, votes: 26000,
    tmdb_status: 'Released', trailer: 'https://www.youtube.com/watch?v=vKQi3bBA1y8', imdb_id: 'tt0133093', runtime: 136,
    certification: 'R', requestable: true, state: 'none', mine: false, joinable: false,
    cast: [{ id: 6384, name: 'Keanu Reeves', photo: null, character: 'Neo' }],
    crew: [{ id: 9340, name: 'Lana Wachowski', photo: null, jobs: ['Director', 'Writer'] }],
  };
  const show = {
    kind: 'tv', tmdb_id: 1396, tvdb_id: 81189, title: 'Breaking Bad', original_title: null, year: 2008, last_year: 2013,
    tagline: null, overview: 'A teacher turns to crime.', poster: null, backdrop: null, genres: ['Drama'], rating: 8.9,
    votes: 15000, tmdb_status: 'Ended', trailer: null, imdb_id: null, runtime: 47, certification: 'TV-MA',
    season_count: 3, episode_count: 33, requestable: true, state: 'partial', mine: false, joinable: false,
    cast: [{ id: 17419, name: 'Bryan Cranston', photo: null, character: 'Walter White', episodes: 33 }],
    crew: [{ id: 66633, name: 'Vince Gilligan', photo: null, jobs: ['Creator'] }],
    seasons: [
      { number: 1, name: 'Season 1', state: 'available', complete: true, mine: false, joinable: false },
      { number: 2, name: 'Season 2', state: 'none', complete: false, mine: false, joinable: false },
      { number: 3, name: 'Season 3', state: 'none', complete: false, mine: false, joinable: false },
    ],
  };
  const keanu = {
    id: 6384, name: 'Keanu Reeves', photo: null, bio: 'A Canadian actor.', born: '1964-09-02', died: null,
    place: 'Beirut, Lebanon', known_for: 'Acting', imdb_id: 'nm0000206', server_note: null,
    credits: [
      {
        id: 'acting', title: 'Acting', count: 3,
        items: [
          { kind: 'tv', tmdb_id: 1396, tvdb_id: 81189, title: 'Breaking Bad', year: 2008, poster: null, role: 'A guest', state: 'partial' },
          { kind: 'movie', tmdb_id: 604, title: 'The Matrix Reloaded', year: 2003, poster: null, role: 'Neo', state: 'none', mine: false, joinable: false },
          { kind: 'movie', tmdb_id: 603, title: 'The Matrix', year: 1999, poster: null, role: 'Neo', state: 'available', mine: false, joinable: false },
        ],
      },
      {
        id: 'directing', title: 'Directing', count: 1,
        items: [{ kind: 'movie', tmdb_id: 605, title: 'The Matrix Revolutions', year: 2003, poster: null, role: 'Director', state: 'requested', mine: false, joinable: true }],
      },
    ],
  };

  it('shows a movie with its cast and requests it', async () => {
    let asked = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': () => reply(200, asked ? { ...movie, state: 'requested', mine: true } : movie),
      'POST /api/requests': () => {
        asked = true;
        return reply(201, { id: 9, title: 'The Matrix', status: 'pending' });
      },
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    expect(await screen.findByRole('heading', { level: 1, name: 'The Matrix' })).toBeInTheDocument();
    expect(screen.getByText('1999 · R · 2h 16m')).toBeInTheDocument();
    expect(screen.getByText('Action, Science Fiction')).toBeInTheDocument();
    // The trailer plays in a pop-up with YouTube's privacy player, and can
    // go to YouTube; Esc closes it and puts focus back.
    const trailerButton = screen.getByRole('button', { name: 'Trailer of The Matrix' });
    await user.click(trailerButton);
    const dialog = screen.getByRole('dialog', { name: 'Trailer: The Matrix' });
    const player = within(dialog).getByTitle('Trailer: The Matrix');
    expect(player).toHaveAttribute('src', 'https://www.youtube-nocookie.com/embed/vKQi3bBA1y8?autoplay=1&rel=0');
    expect(player).toHaveAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
    expect(player).toHaveAttribute('credentialless');
    expect(within(dialog).getByRole('link', { name: 'Play on YouTube' })).toHaveAttribute('href', 'https://www.youtube.com/watch?v=vKQi3bBA1y8');
    expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trailerButton).toHaveFocus();
    await user.click(trailerButton);
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'The Matrix on IMDb' })).toHaveAttribute('href', 'https://www.imdb.com/title/tt0133093/');
    expect(screen.getByRole('link', { name: 'The Matrix on TMDB' })).toHaveAttribute('href', 'https://www.themoviedb.org/movie/603');
    const cast = screen.getByRole('region', { name: 'Cast' });
    expect(within(cast).getByRole('link', { name: /Keanu Reeves/ })).toHaveAttribute('href', '/person/6384');
    expect(within(cast).getByText('Neo')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Lana Wachowski' })).toHaveAttribute('href', '/person/9340');
    await user.click(screen.getByRole('button', { name: 'Request The Matrix' }));
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 603 });
    expect(await screen.findByText('You asked for it')).toBeInTheDocument();
  });

  it('fills cast cards: photos with where they came from, film strips for nobody', async () => {
    const cast = [
      { id: 6384, name: 'Keanu Reeves', photo: 'https://image.tmdb.org/k.jpg', photo_from: 'tmdb', character: 'Neo' },
      { id: 2975, name: 'Helen Hughes', photo: 'https://metadata-static.plex.tv/h.jpg', photo_from: 'plex', character: 'Mary' },
      { id: 530, name: 'Mathew Mackay', photo: null, photo_from: null, character: 'Michael, a boy who loses all of his hair' },
    ];
    let badges = true;
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': () => reply(200, { ...movie, state: 'available', cast, photo_badges: badges }),
    });
    const { unmount } = renderAt('/title/movie/603');
    const region = await screen.findByRole('region', { name: 'Cast' });
    expect(within(region).getByTitle('Photo from Plex')).toBeInTheDocument();
    expect(within(region).getByTitle('Photo from TMDB')).toBeInTheDocument();
    // Nobody has a photo of him: his initials on a film strip.
    expect(within(region).getByText('MM')).toBeInTheDocument();
    expect(within(region).getByTitle('Michael, a boy who loses all of his hair')).toHaveClass('truncate');
    // On the server: one row (DESIGN-RULES C2.5): where it stands, the quiet
    // links, then "…" with Get a better copy and Report a problem.
    const where = screen.getByText('On the server');
    const more = screen.getByRole('button', { name: 'More for The Matrix' });
    expect(more.parentElement.parentElement).toBe(where.closest('.flex-wrap'));
    const user = userEvent.setup();
    await user.click(more);
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Get a better copy', 'Report a problem']);
    await user.click(screen.getByRole('menuitem', { name: 'Report a problem' }));
    expect(await screen.findByRole('group', { name: /What's wrong with The Matrix/ })).toBeInTheDocument();
    unmount();
    // The admin turned the badges off.
    badges = false;
    renderAt('/title/movie/603');
    const again = await screen.findByRole('region', { name: 'Cast' });
    expect(within(again).queryByTitle('Photo from Plex')).not.toBeInTheDocument();
  });

  it('credits a Wikimedia Commons photo on the person page', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/person/530': {
        id: 530, name: 'Carrie-Anne Moss', photo: 'https://upload.wikimedia.org/m.jpg', photo_from: 'wikimedia', photo_badges: true,
        photo_credit: { by: 'Jane Photo', license: 'CC BY-SA 4.0', license_url: 'https://creativecommons.org/licenses/by-sa/4.0', url: 'https://commons.wikimedia.org/wiki/File:M.jpg' },
        bio: '', born: null, died: null, place: null, known_for: 'Acting', imdb_id: null, credits: [],
      },
    });
    renderAt('/person/530');
    expect(await screen.findByRole('link', { name: 'Jane Photo' })).toHaveAttribute('href', 'https://commons.wikimedia.org/wiki/File:M.jpg');
    expect(screen.getByRole('link', { name: 'CC BY-SA 4.0' })).toHaveAttribute('href', 'https://creativecommons.org/licenses/by-sa/4.0');
    expect(screen.getByTitle('Photo from Wikimedia Commons')).toBeInTheDocument();
  });

  it("opens a show from its TVDB number and requests the seasons it's missing", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tvdb/81189': show,
      'POST /api/requests': () => reply(201, { id: 10, title: 'Breaking Bad', status: 'pending' }),
    });
    renderAt('/title/tvdb/81189');
    const user = userEvent.setup();
    expect(await screen.findByRole('heading', { level: 1, name: 'Breaking Bad' })).toBeInTheDocument();
    expect(screen.getByText('2008–2013 · TV-MA · 47 min an episode · 3 seasons, 33 episodes')).toBeInTheDocument();
    expect(screen.getByLabelText('Season 1')).toBeDisabled();
    expect(screen.getByRole('link', { name: 'Vince Gilligan' })).toHaveAttribute('href', '/person/66633');
    // One line under the name: who they play; their episodes in its tooltip.
    expect(screen.getByTitle('Walter White (33 episodes)')).toHaveTextContent('Walter White');
    await user.click(screen.getByRole('button', { name: 'Request 2 seasons' }));
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'tv', tvdb_id: 81189, seasons: [2, 3] });
  });

  it("says why a title page can't open", async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/1': () => reply(409, { detail: 'Title pages need a TMDB key. An admin adds it in Settings.' }),
    });
    renderAt('/title/movie/1');
    expect(await screen.findByRole('alert')).toHaveTextContent('Title pages need a TMDB key');
    expect(screen.getByRole('button', { name: 'Back' })).toBeInTheDocument();
  });

  it('shows everything a person made, only the missing ones, and requests one', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/person/6384': keanu,
      'POST /api/requests': () => reply(201, { id: 11, title: 'The Matrix Reloaded', status: 'pending' }),
    });
    renderAt('/person/6384');
    const user = userEvent.setup();
    expect(await screen.findByRole('heading', { level: 1, name: 'Keanu Reeves' })).toBeInTheDocument();
    expect(screen.getByText('Known for acting')).toBeInTheDocument();
    expect(screen.getByText(/^Born Sep 2, 1964 in Beirut, Lebanon \(age \d+\)$/)).toBeInTheDocument();
    const acting = screen.getByRole('region', { name: 'Acting' });
    expect(within(acting).getByRole('link', { name: 'Seasons of Breaking Bad' })).toHaveAttribute('href', '/title/tv/1396');
    expect(within(acting).getByText('Partly here')).toBeInTheDocument();
    expect(within(acting).getByText('On the server')).toBeInTheDocument();
    expect(within(acting).getAllByRole('link', { name: 'The Matrix' })[0]).toHaveAttribute('href', '/title/movie/603');
    const directing = screen.getByRole('region', { name: 'Directing' });
    expect(within(directing).getByRole('button', { name: 'Notify me about The Matrix Revolutions' })).toBeInTheDocument();

    await user.click(screen.getByRole('switch', { name: 'Only missing' }));
    expect(within(acting).queryByText('The Matrix')).not.toBeInTheDocument();
    expect(within(acting).queryByText('Breaking Bad')).not.toBeInTheDocument();
    expect(within(acting).getByText('(1 of 3)')).toBeInTheDocument();
    expect(within(directing).getByText('Nothing missing here.')).toBeInTheDocument();

    await user.click(within(acting).getByRole('button', { name: 'Request The Matrix Reloaded' }));
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix Reloaded is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 604 });
  });

  it('finds people in Search', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=person&q=keanu': [
        { kind: 'person', id: 6384, name: 'Keanu Reeves', photo: null, known_for: 'Acting', known_titles: ['The Matrix', 'John Wick'] },
      ],
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'People' }));
    await user.type(screen.getByPlaceholderText('Find an actor, director or writer'), 'keanu');
    await searchNow(user);
    expect(await screen.findByRole('link', { name: 'Keanu Reeves' })).toHaveAttribute('href', '/person/6384');
    expect(screen.getByText('The Matrix, John Wick')).toBeInTheDocument();
  });

  it('opens title pages from Discover, Search results and requests', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/discover?kind=movie&row=trending': {
        ready: true,
        rows: [{ id: 'trending-movie', kind: 'movie', title: 'Trending movies', error: null, items: [{ ...matrix, tmdb_id: 604, title: 'The Matrix Reloaded' }] }],
      },
      'GET /api/discover?kind=movie&row=popular': { ready: true, rows: [] },
      [MINE]: minePage([{ ...pendingReq, kind: 'tv', title: 'Breaking Bad', seasons: [2], tvdb_id: 81189, tmdb_id: null }]),
    });
    renderAt('/');
    const row = await screen.findByRole('region', { name: 'Trending movies' });
    expect(within(row).getByRole('link', { name: 'The Matrix Reloaded' })).toHaveAttribute('href', '/title/movie/604');
    cleanup();
    renderAt('/requests');
    expect(await screen.findByRole('link', { name: 'Breaking Bad, season 2' })).toHaveAttribute('href', '/title/tvdb/81189');
    expect(screen.getByRole('link', { name: 'Open Breaking Bad' })).toHaveAttribute('href', '/title/tvdb/81189');
  });
});

describe('trailerKey', () => {
  it("takes only a YouTube video id from a trailer's address", async () => {
    const { trailerKey } = await import('./trailer.js');
    expect(trailerKey('https://www.youtube.com/watch?v=vKQi3bBA1y8')).toBe('vKQi3bBA1y8');
    expect(trailerKey('https://www.youtube.com/watch?v=x"><script>')).toBeNull();
    expect(trailerKey('https://www.youtube.com/watch?v=abc')).toBeNull();
    expect(trailerKey('not an address')).toBeNull();
    expect(trailerKey(null)).toBeNull();
  });

  it('shows the player only where the page\'s embedder policy lets it load', async () => {
    const { canEmbed } = await import('./trailer.js');
    const frame = (withMark) => ({ prototype: withMark ? { credentialless: false } : {} });
    expect(canEmbed({ crossOriginIsolated: false, HTMLIFrameElement: frame(false) })).toBe(true);
    expect(canEmbed({ crossOriginIsolated: true, HTMLIFrameElement: frame(true) })).toBe(true);
    expect(canEmbed({ crossOriginIsolated: true, HTMLIFrameElement: frame(false) })).toBe(false);
  });
});

describe('Book series', () => {
  const fmt = (ebook, audiobook, extra = {}) => [
    { format: 'ebook', state: ebook, joinable: false, mine: false, ...extra },
    { format: 'audiobook', state: audiobook, joinable: false, mine: false },
  ];
  const one = (n, title, extra = {}) => ({
    kind: 'book', title, author: 'Mira Holt', authors: ['Mira Holt'], year: 2015, provider: 'hardcover',
    foreign_id: `lc-${n}`, poster: null, series: 'Lantern Coast', series_position: n, series_id: 7,
    state: 'none', formats: fmt('none', 'none'), place: n, part: 'main', holds: null, out: true, ...extra,
  });
  const none = { kind: 'book', limit: null, used: 0, remaining: null, days: 7, next_free_at: null };
  const coast = {
    id: 7, name: 'Lantern Coast', author: 'Mira Holt',
    books: [
      one(1, "The Keeper's Daughter", { state: 'available', formats: fmt('available', 'none') }),
      one(2, 'Salt and Cinder', { formats: fmt('requested', 'none', { joinable: true }) }),
      one(3, 'The Drowned Bell'),
      one(4, 'Harbor of Glass'),
      one(5, 'The Last Tide', { out: false }),
    ],
    extras: [
      one(6, 'Three Lamps Burning', { place: 2.5, part: 'story' }),
      one(7, 'Lantern Coast: Books 1-3', { place: 1, part: 'box', holds: '1-3' }),
    ],
  };
  const found = { results: [coast], limit: none };
  const search = async (user, words = 'lantern coast') => {
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    await user.type(screen.getByPlaceholderText(/Find a book/), words);
    await searchNow(user);
  };
  const Q = 'q=lantern%20coast';

  beforeEach(() => window.localStorage.clear());

  it('shows the series above the books and asks for what is missing after a yes', async () => {
    let asked = false;
    const after = { ...coast, books: coast.books.map((b) => (b.out && b.state === 'none' ? { ...b, formats: fmt('requested', 'requested') } : b)) };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [`GET /api/search?kind=book&${Q}`]: [one(1, "The Keeper's Daughter", { formats: fmt('available', 'none') })],
      [`GET /api/search?kind=book&${Q}&keep=false`]: [],
      [`GET /api/search/series?${Q}`]: () => reply(200, asked ? { ...found, results: [after] } : found),
      'POST /api/requests/books': () => {
        asked = true;
        return reply(201, { requests: [{ status: 'pending' }, { status: 'pending' }], joined: 0 });
      },
    });
    const user = userEvent.setup();
    renderAt('/search');
    await search(user);
    const card = await screen.findByRole('listitem', { name: 'Lantern Coast series' });
    expect(within(card).getByRole('link', { name: 'Mira Holt' })).toHaveAttribute('href', '/author?name=Mira%20Holt');
    // Both formats: the first has no audiobook yet, so it's missing one.
    expect(card).toHaveTextContent('5 books: 4 missing (1 has the ebook), 1 not out yet');
    await user.click(within(card).getByRole('radio', { name: 'Ebook' }));
    expect(card).toHaveTextContent('5 books: 1 on the server, 1 requested, 2 missing, 1 not out yet');
    expect(within(card).getByRole('link', { name: 'Choose books of Lantern Coast' })).toHaveAttribute('href', '/series/7?as=ebook');
    // It comes before the books.
    const single = screen.getByRole('heading', { name: "The Keeper's Daughter" });
    expect(card.compareDocumentPosition(single) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    await user.click(within(card).getByRole('button', { name: 'Request all 2 missing books of Lantern Coast' }));
    expect(card).toHaveTextContent('Request these 2 books as ebooks?');
    expect(within(card).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Book 3 The Drowned Bell', 'Book 4 Harbor of Glass',
    ]);
    expect(bodyOf(fetchMock, 'POST', '/api/requests/books')).toBeUndefined();
    await user.click(within(card).getByRole('button', { name: 'Yes, request 2' }));
    expect(await screen.findByText(/2 books requested/)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/books')).toEqual({
      items: [{ provider: 'hardcover', foreign_id: 'lc-3' }, { provider: 'hardcover', foreign_id: 'lc-4' }],
      formats: ['ebook'], series: 7,
    });
    const now = screen.getByRole('listitem', { name: 'Lantern Coast series' });
    await vi.waitFor(() => expect(within(now).queryByRole('button', { name: /Request all/ })).not.toBeInTheDocument());
    expect(within(now).getByRole('link', { name: 'See the books of Lantern Coast' })).toBeInTheDocument();
  });

  it('says before sending that a series goes over the limit', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      [`GET /api/search?kind=book&${Q}`]: [],
      [`GET /api/search/series?${Q}`]: { ...found, limit: { ...none, limit: 3, used: 2, remaining: 1 } },
    });
    const user = userEvent.setup();
    renderAt('/search');
    await search(user);
    const card = await screen.findByRole('listitem', { name: 'Lantern Coast series' });
    await user.click(within(card).getByRole('radio', { name: 'Ebook' }));
    expect(card).toHaveTextContent('That counts as 2 books, and you can still ask for 1. Pick some with Choose books.');
    expect(within(card).getByRole('button', { name: /Request all 2/ })).toBeDisabled();
    // The series was found, so it doesn't say nothing was.
    expect(screen.queryByText(/Nothing found/)).not.toBeInTheDocument();
  });

  it('shows the books first and keeps looking for series', async () => {
    let answer;
    mockFetch({
      'GET /api/auth/status': status(kid),
      [`GET /api/search?kind=book&${Q}`]: [one(3, 'The Drowned Bell')],
      [`GET /api/search/series?${Q}`]: () => new Promise((done) => {
        answer = (body) => done({ ok: true, status: 200, json: () => Promise.resolve(body) });
      }),
    });
    const user = userEvent.setup();
    renderAt('/search');
    await search(user);
    expect(await screen.findByRole('heading', { name: 'The Drowned Bell' })).toBeInTheDocument();
    expect(screen.getByText('Looking for series…')).toBeInTheDocument();
    expect(screen.getByTestId('looking-for-series')).toBeInTheDocument();
    await act(async () => answer({ results: [], limit: none }));
    // None: no card, and no room kept for one.
    expect(screen.queryByText('Looking for series…')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Series' })).not.toBeInTheDocument();
  });

  it('shows no card, and no error, when series can’t be looked up', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      [`GET /api/search?kind=book&${Q}`]: [],
      [`GET /api/search/series?${Q}`]: () => reply(502, { detail: "Couldn't reach Bindarr." }),
    });
    const user = userEvent.setup();
    renderAt('/search');
    await search(user);
    expect(await screen.findByText(/Nothing found/)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Series' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Couldn't reach/)).not.toBeInTheDocument();
  });

  it('opens the series in reading order with the missing books ticked', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/series/7': { ...coast, limit: { ...none, limit: 3, used: 0, remaining: 3 } },
      'POST /api/requests/books': () => reply(201, { requests: [{ status: 'pending' }, { status: 'pending' }], joined: 0 }),
    });
    const user = userEvent.setup();
    renderAt('/series/7?as=ebook');
    expect(await screen.findByRole('heading', { name: 'Lantern Coast' })).toBeInTheDocument();
    const main = screen.getByRole('region', { name: 'Books in order' });
    expect(within(main).getAllByRole('checkbox').map((b) => [b.getAttribute('aria-label') || b.textContent, b.checked]))
      .toHaveLength(5);
    const tick = (name) => screen.getByRole('checkbox', { name: `Select ${name}` });
    expect(tick('The Drowned Bell')).toBeChecked();
    expect(tick('Harbor of Glass')).toBeChecked();
    expect(tick('The Last Tide')).not.toBeChecked();
    expect(main).toHaveTextContent('Not out yet');
    const more = screen.getByRole('region', { name: 'Short stories, companions and box sets' });
    expect(more).toHaveTextContent('Books 1-3');
    expect(tick('Three Lamps Burning')).not.toBeChecked();
    // Leave one out, add a short story.
    await user.click(tick('Harbor of Glass'));
    await user.click(tick('Three Lamps Burning'));
    await user.click(screen.getByRole('button', { name: 'Request selected (2)' }));
    expect(await screen.findByRole('status')).toHaveTextContent('2 books requested');
    expect(bodyOf(fetchMock, 'POST', '/api/requests/books')).toEqual({
      items: [{ provider: 'hardcover', foreign_id: 'lc-3' }, { provider: 'hardcover', foreign_id: 'lc-6' }],
      formats: ['ebook'], series: 7,
    });
    // What was left out isn't ticked again.
    expect(tick('Harbor of Glass')).not.toBeChecked();
  });

  it("says when a series isn't known", async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/series/9': () => reply(404, { detail: "Bindarr's book source doesn't know that series." }),
    });
    renderAt('/series/9');
    expect(await screen.findByRole('alert')).toHaveTextContent("doesn't know that series");
  });

  it('opens the same list from a book’s page', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/book/hardcover/lc-3': one(3, 'The Drowned Bell', { overview: null }),
      'GET /api/series/7': { ...coast, limit: none },
    });
    renderAt('/book/hardcover/lc-3');
    expect(await screen.findByRole('link', { name: 'Book 3 of 5 in Lantern Coast' })).toHaveAttribute('href', '/series/7?as=both');
  });

  it('counts each format toward the limit', () => {
    const both = ['ebook', 'audiobook'];
    const todo = missing(coast.books, both);
    expect(todo.map((b) => b.foreign_id)).toEqual(['lc-1', 'lc-2', 'lc-3', 'lc-4']);
    expect(unitsOf(todo, both)).toBe(6);
    expect(tooMany(todo, both, { limit: 10, remaining: 6, days: 7 })).toBeNull();
    expect(tooMany(todo, both, { limit: 10, remaining: 5, days: 7 }))
      .toBe('That counts as 6 books, and you can still ask for 5. An ebook and its audiobook count as 2.');
    expect(tooMany(todo, both, { limit: 10, remaining: 0, days: 7 })).toBe("You've used your 10 books for the last 7 days.");
    expect(tooMany(todo, both, { limit: 0, remaining: 0, days: 7 })).toBe("Your account isn't set up to request books.");
    expect(tooMany(todo, both, none)).toBeNull();
    expect(standLine([], both)).toBe('');
    expect(placeLine({ place: 2.5 })).toBe('Book 2.5');
    expect(placeLine({ place: null })).toBe('Companion book');
    expect(inSeries({ series_position: 2.5 }, coast)).toBeNull();
    expect(inSeries({ series_position: 1 }, null)).toBeNull();
  });
});

describe('Books and authors', () => {
  const fmt = (ebook, audiobook, extra = {}) => [
    { format: 'ebook', state: ebook, joinable: false, mine: false, ...extra.ebook },
    { format: 'audiobook', state: audiobook, joinable: false, mine: false, ...extra.audiobook },
  ];
  const hc = (id, title, extra = {}) => ({
    kind: 'book', title, author: 'Brandon Sanderson', authors: ['Brandon Sanderson'], year: 2006,
    provider: 'hardcover', foreign_id: id, poster: null, series: null, series_position: null,
    state: 'none', formats: fmt('none', 'none'), ...extra,
  });
  const empire = hc('hc-1', 'The Final Empire', {
    series: 'Mistborn', series_position: 1, overview: 'A thief.', publisher: 'Tor', pages: 541, published: '2006',
  });

  it('shows a book with its author and series, and requests both formats', async () => {
    // An Ebook pick saved by an author page doesn't change where a book's page starts.
    window.localStorage.setItem('requestarr_book_format', 'ebook');
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/book/hardcover/hc-1': { ...empire, formats: fmt('none', 'none') },
      'POST /api/requests': () => reply(201, { id: 5, title: 'The Final Empire', status: 'pending' }),
    });
    renderAt('/book/hardcover/hc-1');
    expect(await screen.findByRole('heading', { name: 'The Final Empire' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Brandon Sanderson' })).toHaveAttribute('href', '/author?name=Brandon%20Sanderson');
    expect(screen.getByRole('link', { name: 'Book 1 of Mistborn' })).toBeInTheDocument();
    expect(screen.getByText('2006 · 541 pages · Tor')).toBeInTheDocument();
    expect(screen.getByText('A thief.')).toBeInTheDocument();
    const user = userEvent.setup();
    // Both is picked to start with.
    expect(screen.getByRole('radio', { name: 'Both' })).toHaveAttribute('aria-checked', 'true');
    await user.click(screen.getByRole('button', { name: 'Request The Final Empire, both' }));
    expect(await screen.findByRole('status')).toHaveTextContent('waits for approval');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'book', provider: 'hardcover', foreign_id: 'hc-1', formats: ['ebook', 'audiobook'],
    });
    window.localStorage.clear();
  });

  it('says which formats are still being looked for', async () => {
    const at = new Date();
    at.setHours(9, 15, 0, 0);
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/book/hardcover/hc-1': {
        ...empire, formats: fmt('available', 'requested'),
        searches: [{ format: 'audiobook', last_searched_at: at.toISOString(), misses: 2 }],
      },
    });
    renderAt('/book/hardcover/hc-1');
    expect(await screen.findByText(
      'Audiobook: still looking. Last checked today at 9:15 AM. No copy has turned up yet, and it keeps checking by itself.',
    )).toBeInTheDocument();
    expect(screen.queryByText(/^Ebook: still looking/)).not.toBeInTheDocument();
  });

  it('starts on the format that is missing', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/book/hardcover/hc-1': { ...empire, formats: fmt('available', 'none') },
    });
    renderAt('/book/hardcover/hc-1');
    expect(await screen.findByRole('button', { name: 'Request The Final Empire, audiobook' })).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Audiobook' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByText('Ebook: On the server · Audiobook: Not here yet')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('radio', { name: 'Ebook' }));
    expect(screen.queryByRole('button', { name: /^Request The Final Empire/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Both' }));
    expect(screen.getByRole('button', { name: 'Request The Final Empire, audiobook' })).toBeInTheDocument();
  });

  it("shows an author's books by series and requests a series", async () => {
    window.localStorage.clear();
    const page = {
      name: 'Brandon Sanderson', photo: null, bio: 'Writes long books.', born_year: 1975, death_year: null,
      source: 'hardcover', series_known: true, total: 4,
      series: [{
        name: 'Mistborn',
        books: [
          { ...empire, formats: fmt('available', 'none') },
          hc('hc-2', 'The Well of Ascension', { series: 'Mistborn', series_position: 2 }),
          hc('hc-3', 'The Hero of Ages', {
            series: 'Mistborn', series_position: 3, formats: fmt('requested', 'none', { ebook: { joinable: true } }),
          }),
        ],
      }],
      books: [hc('hc-4', 'Elantris')],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/author?name=Brandon%20Sanderson': page,
      'POST /api/requests/books': () =>
        reply(201, { requests: [{ id: 7, title: 'The Well of Ascension', status: 'pending' }], joined: 1, skipped: [], unknown: 0 }),
    });
    renderAt('/author?name=Brandon%20Sanderson');
    expect(await screen.findByRole('heading', { name: 'Brandon Sanderson' })).toBeInTheDocument();
    expect(screen.getByText('Born 1975')).toBeInTheDocument();
    expect(screen.getByText('4 books · 1 series')).toBeInTheDocument();
    const mistborn = screen.getByRole('region', { name: 'Mistborn' });
    expect(within(mistborn).getByRole('link', { name: 'The Final Empire' })).toHaveAttribute('href', '/book/hardcover/hc-1');
    expect(within(mistborn).getByText('On the server')).toBeInTheDocument();
    expect(within(mistborn).getByRole('button', { name: 'Notify me about The Hero of Ages' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Other books' })).toHaveTextContent('Elantris');
    // Only missing hides what's on the server.
    const user = userEvent.setup();
    await user.click(screen.getByRole('switch', { name: 'Only missing' }));
    expect(within(mistborn).queryByText('The Final Empire')).not.toBeInTheDocument();
    await user.click(screen.getByRole('switch', { name: 'Only missing' }));
    expect(screen.getByRole('button', { name: "Request all of Brandon Sanderson's books (2)" })).toBeInTheDocument();
    await user.click(within(mistborn).getByRole('button', { name: 'Request the Mistborn series (1)' }));
    await user.click(within(mistborn).getByRole('button', { name: 'Yes, request 1' }));
    expect(await screen.findByRole('status')).toHaveTextContent(
      "The Well of Ascension requested. They wait for approval. You're on the list for 1 book someone else asked for.",
    );
    expect(bodyOf(fetchMock, 'POST', '/api/requests/books')).toEqual({
      items: [{ provider: 'hardcover', foreign_id: 'hc-2' }, { provider: 'hardcover', foreign_id: 'hc-3' }],
      formats: ['ebook'],
    });
  });

  it("ticks some of an author's books and requests just those", async () => {
    window.localStorage.clear();
    const page = {
      name: 'Brandon Sanderson', photo: null, bio: null, born_year: null, death_year: null,
      source: 'hardcover', series_known: true, total: 5,
      series: [{
        name: 'Mistborn',
        books: [
          { ...empire, formats: fmt('available', 'none') },
          hc('hc-2', 'The Well of Ascension', { series: 'Mistborn', series_position: 2 }),
          hc('hc-3', 'The Hero of Ages', {
            series: 'Mistborn', series_position: 3, formats: fmt('requested', 'none', { ebook: { joinable: true } }),
          }),
        ],
      }],
      books: [hc('hc-4', 'Elantris'), hc('hc-5', 'Warbreaker')],
    };
    let tries = 0;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/author?name=Brandon%20Sanderson': page,
      'POST /api/requests/books': () => {
        tries += 1;
        if (tries === 1) return reply(409, { detail: 'That would go over your limit of 5 books a week.' });
        return reply(201, {
          requests: [{ id: 8, title: 'The Well of Ascension', status: 'pending' }, { id: 9, title: 'Warbreaker', status: 'pending' }],
          joined: 0, skipped: [], unknown: 0,
        });
      },
    });
    renderAt('/author?name=Brandon%20Sanderson');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Select' }));
    // While selecting, Request all steps aside; what's here or asked for can't be ticked.
    expect(screen.queryByRole('button', { name: /^Request all/ })).not.toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Select The Final Empire' })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: 'Select The Hero of Ages' })).toBeDisabled();
    const mistborn = screen.getByRole('region', { name: 'Mistborn' });
    expect(within(mistborn).getByText('On the server')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request selected (0)' })).toBeDisabled();
    // One whole group, then one more book.
    // Show one series at a time, or all.
    await user.click(screen.getByRole('button', { name: 'Other books (2)' }));
    expect(screen.queryByRole('region', { name: 'Mistborn' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Other books (2)' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: 'Mistborn (3)' }));
    expect(screen.queryByRole('region', { name: 'Other books' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Select series (1) in Mistborn' }));
    expect(screen.getByRole('checkbox', { name: 'Select The Well of Ascension' })).toBeChecked();
    expect(screen.getByRole('button', { name: 'Clear in Mistborn' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'All' }));
    await user.click(screen.getByRole('checkbox', { name: 'Select Warbreaker' }));
    expect(screen.getByText('2 books selected')).toBeInTheDocument();
    // Over the limit: nothing is asked for, and the ticks stay.
    await user.click(screen.getByRole('button', { name: 'Request selected (2)' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('over your limit');
    expect(screen.getByRole('checkbox', { name: 'Select Warbreaker' })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Request selected (2)' }));
    expect(await screen.findByRole('status')).toHaveTextContent('2 books requested. They wait for approval.');
    expect(JSON.parse(fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests/books' && i.method === 'POST')[1][1].body)).toEqual({
      items: [{ provider: 'hardcover', foreign_id: 'hc-2' }, { provider: 'hardcover', foreign_id: 'hc-5' }],
      formats: ['ebook'],
    });
    // Done selecting.
    expect(screen.queryByRole('checkbox', { name: /^Select / })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'OK' }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('stops selecting on Cancel', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/author?name=Brandon%20Sanderson': {
        name: 'Brandon Sanderson', photo: null, bio: null, born_year: null, death_year: null,
        source: 'hardcover', series_known: true, total: 1, series: [], books: [hc('hc-4', 'Elantris')],
      },
    });
    renderAt('/author?name=Brandon%20Sanderson');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Select' }));
    await user.click(screen.getByRole('checkbox', { name: 'Select Elantris' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('checkbox', { name: 'Select Elantris' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Elantris' })).toHaveAttribute('href', '/book/hardcover/hc-4');
    await user.click(screen.getByRole('button', { name: 'Select' }));
    expect(screen.getByRole('checkbox', { name: 'Select Elantris' })).not.toBeChecked();
  });

  it('says when nothing is known about an author', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/author?name=Nobody%20Atall': {
        name: 'Nobody Atall', photo: null, bio: null, born_year: null, death_year: null, source: null,
        series_known: false, total: 0, series: [], books: [],
      },
    });
    renderAt('/author?name=Nobody%20Atall');
    expect(await screen.findByText('Bindarr found no books by Nobody Atall.')).toBeInTheDocument();
  });

  it('links authors from book search results', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=book&q=elantris': [hc('hc-4', 'Elantris')],
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    await user.type(screen.getByLabelText('Search'), 'elantris');
    await searchNow(user);
    expect(await screen.findByRole('link', { name: 'Brandon Sanderson' })).toHaveAttribute('href', '/author?name=Brandon%20Sanderson');
    expect(screen.getByRole('link', { name: 'Elantris' })).toHaveAttribute('href', '/book/hardcover/hc-4');
  });

  it('approves books asked for together in one go', async () => {
    const book = (id, title) => ({
      id, kind: 'book', title, author: 'Brandon Sanderson', formats: ['ebook'], provider: 'hardcover',
      foreign_id: `hc-${id}`, status: 'pending', user: 'kid', error: null, batch: 'abc123abc123',
      batch_label: 'Mistborn (2 books)', created_at: '2026-12-12T10:00:00Z',
    });
    let approved = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': () => reply(200, approved ? [] : [book(1, 'The Final Empire'), book(2, 'The Well of Ascension')]),
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      'POST /api/requests/batch/abc123abc123/approve': () => {
        approved = true;
        return reply(200, []);
      },
    });
    renderAt('/approvals');
    expect(await screen.findByText('Mistborn (2 books)')).toBeInTheDocument();
    expect(screen.queryByText(/The Final Empire/)).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Show the books' }));
    expect(screen.getByText(/The Final Empire/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Approve all 2: Mistborn (2 books)' }));
    expect(await screen.findByText('Nothing waiting.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests/batch/abc123abc123/approve' && i.method === 'POST')).toBe(true);
  });
});

describe('Comics', () => {
  const issue = (id, number, extra = {}) => ({
    kind: 'comic', scope: 'issue', id, target: `4000-${id}`, number, name: null, title: `Saga #${number}`,
    poster: null, cover_date: '2012-03-01', year: 2012, volume: { id: 99, name: 'Saga' }, state: 'none',
    joinable: false, mine: false, ...extra,
  });
  const saga = {
    kind: 'comic', scope: 'run', id: 99, target: '4050-99', title: 'Saga', year: 2012, publisher: 'Image',
    poster: null, deck: 'Space opera.', description: 'An epic.', site_url: 'https://comicvine.gamespot.com/saga/4050-99/',
    issue_count: 3, have: 1, missing: 2, followed: false, state: 'none', joinable: false, mine: false,
    people: [{ id: 7, name: 'Brian K. Vaughan', count: 54, photo: null }],
    issues: [
      issue(1001, '1', { name: 'Chapter One', title: 'Saga #1: Chapter One' }),
      issue(1002, '2', { state: 'available' }),
      issue(1003, '3', { state: 'requested', joinable: true }),
    ],
  };

  it('shows a run with its creators and issues, and asks before requesting it', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/comic/run/99': saga,
      'POST /api/requests': () => reply(201, { id: 5, title: 'Saga', status: 'pending' }),
    });
    renderAt('/comic/run/99');
    expect(await screen.findByRole('heading', { name: 'Saga' })).toBeInTheDocument();
    expect(screen.getByText('2012 · Image · 3 issues')).toBeInTheDocument();
    expect(screen.getByText('1 of 3 on the server')).toBeInTheDocument();
    const creators = screen.getByRole('region', { name: 'Creators' });
    expect(within(creators).getByRole('link', { name: 'Brian K. Vaughan' })).toHaveAttribute('href', '/comic/person/7');
    expect(within(creators).getByText('54 issues')).toBeInTheDocument();
    const issues = screen.getByRole('region', { name: 'Issues' });
    expect(within(issues).getByRole('link', { name: '#1 Chapter One' })).toHaveAttribute('href', '/comic/issue/1001');
    expect(within(issues).getByText('On the server')).toBeInTheDocument();
    expect(within(issues).getByRole('button', { name: 'Notify me about Saga #3' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'ComicVine' })).toHaveAttribute('href', saga.site_url);
    const user = userEvent.setup();
    await user.click(within(issues).getByRole('switch', { name: 'Only missing' }));
    expect(within(issues).queryByText('#2')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request run: Saga' }));
    expect(screen.getByText('Request 2 issues of Saga, and new ones as they come out? It counts as one comic.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests' && i?.method === 'POST')).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Yes, request' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saga is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'comic', provider: 'comicvine', foreign_id: '4050-99' });
  });

  it('shows an issue with its creators, run and story arcs, and requests it straight away', async () => {
    const page = {
      ...issue(1001, '1', { name: 'Chapter One', title: 'Saga #1: Chapter One' }),
      deck: null, description: 'The start.', site_url: null,
      credits: [
        { id: 7, name: 'Brian K. Vaughan', roles: ['Writer'], photo: null },
        { id: 8, name: 'Fiona Staples', roles: ['Artist', 'Cover'], photo: null },
      ],
      arcs: [{ id: 55, name: 'Chapter One', target: '4045-55' }],
      run: { id: 99, name: 'Saga', target: '4050-99', followed: true, requested: false },
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/comic/issue/1001': page,
      'POST /api/requests': () => reply(201, { id: 6, title: 'Saga #1: Chapter One', status: 'approved' }),
    });
    renderAt('/comic/issue/1001');
    expect(await screen.findByRole('heading', { name: 'Saga #1: Chapter One' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Saga' })).toHaveAttribute('href', '/comic/run/99');
    expect(screen.getByText(/followed: new issues come on their own/)).toBeInTheDocument();
    expect(screen.getByText('Artist, Cover')).toBeInTheDocument();
    const arcs = screen.getByRole('region', { name: 'Story arcs' });
    expect(within(arcs).getByRole('link', { name: 'Chapter One' })).toHaveAttribute('href', '/comic/arc/55');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Request: Saga #1: Chapter One' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saga #1: Chapter One is requested and on its way.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'comic', provider: 'comicvine', foreign_id: '4000-1001' });
  });

  it("shows a creator's runs grouped by role", async () => {
    const run = (id, title, extra) => ({
      kind: 'comic', scope: 'run', id, target: `4050-${id}`, title, year: 2004, publisher: 'Image', poster: null,
      issue_count: 30, have: 0, followed: false, state: 'none', joinable: false, mine: false, ...extra,
    });
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/comic/person/8': {
        id: 8, name: 'Fiona Staples', photo: null, born_year: 1985, death_year: null, country: 'Canada',
        issue_count: 120, bio: 'Draws Saga.', deck: null, site_url: null, total: 3,
        groups: [
          { role: 'Writer', runs: [run(300, 'Ex Machina', { roles: ['Writer'], by_person: 1 })] },
          { role: 'Artist', runs: [run(99, 'Saga', { roles: ['Artist', 'Cover'], by_person: 2, state: 'available' })] },
          { role: 'More runs', runs: [run(200, 'Paper Girls', { roles: [], by_person: 1 })] },
        ],
      },
    });
    renderAt('/comic/person/8');
    expect(await screen.findByRole('heading', { name: 'Fiona Staples' })).toBeInTheDocument();
    expect(screen.getByText('Born 1985 · Canada · 120 issues')).toBeInTheDocument();
    const artist = screen.getByRole('region', { name: 'Artist' });
    expect(within(artist).getByRole('link', { name: 'Saga' })).toHaveAttribute('href', '/comic/run/99');
    expect(within(artist).getByText('Artist, Cover · 2 issues')).toBeInTheDocument();
    expect(within(artist).getByText('On the server')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'More runs' })).toHaveTextContent('Paper Girls');
    expect(screen.getByText(/only their busiest runs are sorted by role/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('switch', { name: 'Only missing' }));
    expect(within(artist).queryByText('Saga')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request run: Ex Machina' })).toBeInTheDocument();
  });

  it('finds comic runs in Search', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=comic&q=saga': [{ ...saga, people: undefined, issues: undefined }],
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Comics' }));
    await user.type(screen.getByRole('textbox', { name: 'Search' }), 'saga');
    await searchNow(user);
    expect(await screen.findByRole('link', { name: 'Saga' })).toHaveAttribute('href', '/comic/run/99');
    expect(screen.getByText('2012 · Image · 3 issues')).toBeInTheDocument();
    expect(screen.getByText('Space opera.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request run: Saga' })).toBeInTheDocument();
  });
});

describe('Appearance', () => {
  it('picks System, Light or Dark for this browser', async () => {
    const prefs = { email: null, email_alerts: false, email_events: [], choices: [], email_ready: false };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
    });
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false, addEventListener() {}, removeEventListener() {} })));
    localStorage.removeItem('requestarr.theme');
    renderAt('/account');
    const user = userEvent.setup();
    const group = await screen.findByRole('radiogroup', { name: 'Appearance' });
    expect(within(group).getByRole('radio', { name: 'System' })).toHaveAttribute('aria-checked', 'true');
    await user.click(within(group).getByRole('radio', { name: 'Light' }));
    expect(within(group).getByRole('radio', { name: 'Light' })).toHaveAttribute('aria-checked', 'true');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(localStorage.getItem('requestarr.theme')).toBe('light');
    await user.click(within(group).getByRole('radio', { name: 'System' }));
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(localStorage.getItem('requestarr.theme')).toBeNull();
  });
});

describe('About', () => {
  it("shows TMDB's logo and notice, word for word, with the other credits", async () => {
    const prefs = { email: null, email_alerts: false, email_events: [], choices: [], email_ready: false };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
    });
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll; // jsdom has none
    renderAt('/account#about');
    const about = await screen.findByRole('region', { name: 'About' });
    // It scrolls once the page has drawn, which can be a moment after.
    await vi.waitFor(() => expect(scroll).toHaveBeenCalled());
    expect(within(about).getByRole('img', { name: 'TMDB' })).toHaveAttribute('src', '/tmdb.svg');
    expect(about).toHaveTextContent(
      'This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.',
    );
    expect(about).toHaveTextContent('Trending and Popular books come from Open Library.');
    expect(within(about).getByRole('link', { name: 'Source code' })).toHaveAttribute(
      'href',
      'https://github.com/mrjustinstudio/requestarr',
    );
    expect(within(about).getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy?lang=en');
  });
});

describe('Backups', () => {
  const BACKUP = {
    name: 'requestarr-20261227-030000-daily.zip', kind: 'daily', size: 2_400_000, version: '0.9.0', schema: 2,
    made_at: '2026-12-27T03:00:00+00:00',
  };

  it('lists backups, backs up now, and restores only after asking', async () => {
    const restoreReply = { restored: BACKUP, before: { ...BACKUP, kind: 'before-restore' } };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/backups': { settings: { daily: true, keep: 7 }, backups: [BACKUP] },
      'POST /api/settings/backups': () => reply(201, { ...BACKUP, kind: 'manual', size: 2_000 }),
      [`POST /api/settings/backups/${BACKUP.name}/restore`]: () => reply(200, restoreReply),
    });
    renderAt('/settings/backups');
    expect(await screen.findByText('Daily')).toBeInTheDocument();
    expect(screen.getByText('2.3 MB')).toBeInTheDocument();
    expect(screen.getByText(/contain your keys/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Download the backup/ })).toHaveAttribute(
      'href', `/api/settings/backups/${BACKUP.name}`,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Back up now' }));
    expect(await screen.findByText('Backed up (2.0 KB).')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Restore the backup from/ }));
    const ask = screen.getByRole('alertdialog');
    expect(within(ask).getByText(/backs up how things are now first/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => u.endsWith('/restore'))).toBe(false);
    await user.click(within(ask).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Restore the backup from/ }));
    await user.click(screen.getByRole('button', { name: 'Yes, restore' }));
    expect(await screen.findByText(/Restored the backup from/)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', `/api/settings/backups/${BACKUP.name}/restore`)).toEqual({ confirm: true });
  });

  it('restores an uploaded file after asking, and saves the daily choice', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/backups': { settings: { daily: true, keep: 7 }, backups: [] },
      'POST /api/settings/backups/upload': () => reply(200, { restored: BACKUP, before: BACKUP }),
      'PUT /api/settings/backups/settings': () => reply(200, { daily: false, keep: 3 }),
    });
    renderAt('/settings/backups');
    expect(await screen.findByText('No backups yet.')).toBeInTheDocument();
    const user = userEvent.setup();
    const file = new File(['PK'], 'old.zip', { type: 'application/zip' });
    await user.upload(screen.getByLabelText('Backup file to restore'), file);
    expect(screen.getByText('Restore from old.zip?')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Yes, restore' }));
    expect(await screen.findByText(/Restored the backup from/)).toBeInTheDocument();
    const upload = fetchMock.mock.calls.find(([u]) => u === '/api/settings/backups/upload');
    expect(upload[1].body).toBe(file);
    await user.click(screen.getByLabelText('Back up by itself once a day'));
    const keep = screen.getByLabelText('Daily backups to keep');
    await user.clear(keep);
    await user.type(keep, '0');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    await user.clear(keep);
    await user.type(keep, '3');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(bodyOf(fetchMock, 'PUT', '/api/settings/backups/settings')).toEqual({ daily: false, keep: 3 }),
    );
  });
});

describe('System', () => {
  const TODAY_2_10 = (() => {
    const d = new Date();
    d.setHours(14, 10, 0, 0);
    return d.toISOString();
  })();
  const INFO = {
    version: '0.9.0', schema_version: 2, database_bytes: 5_300_000, free_bytes: 900_000_000_000,
    last_backup: { name: 'requestarr-20261227-030000-daily.zip', made_at: '2026-12-27T03:00:00+00:00' },
    update: {
      on: true, current: '0.9.0', newer: true, checked_at: '2026-12-27T09:00:00+00:00',
      tried_at: '2026-12-28T09:00:00+00:00', problem: 'ConnectError',
      latest: { version: '1.0.0', url: 'https://github.com/mrjustinstudio/requestarr/releases/tag/v1.0.0' },
    },
    checks: [
      { key: 'database', name: 'Database', ok: true, detail: 'The database answers.', fix: null },
      { key: 'space', name: 'Free space', ok: false, detail: 'Only 0.4 GB left in the data folder.', fix: 'install' },
      { key: 'tasks', name: 'Tasks', ok: false, detail: 'Last run failed: Check requests.', fix: 'tasks' },
      { key: 'reach:sonarr:2', name: 'Sonarr', ok: false, detail: "Can't reach Sonarr.", fix: 'connections', since: TODAY_2_10 },
    ],
    about: {
      version: '0.9.0', schema_version: 2, started_at: '2026-12-27T08:00:00+00:00', runtime: 'Python 3.15.0 on Linux',
      in_docker: true, data_dir: '/data', url_base: null,
    },
    jobs: [
      { key: 'requests', label: 'Check requests', every_seconds: 300, on: true, running: false,
        last_start: '2026-12-27T10:00:00+00:00', last_end: '2026-12-27T10:00:02+00:00', last_ok: false,
        last_error: 'Sonarr took too long', next_at: '2026-12-27T10:05:02+00:00' },
      { key: 'backup', label: 'Daily backup', every_seconds: 3600, on: true, running: false, last_start: null,
        last_end: null, last_ok: null, last_error: null, next_at: '2026-12-27T11:00:00+00:00' },
    ],
  };

  const UPDATES = {
    ...INFO.update,
    page: 'https://github.com/mrjustinstudio/requestarr/releases',
    releases: [
      { version: '1.0.0', url: 'https://github.com/mrjustinstudio/requestarr/releases/tag/v1.0.0',
        published_at: '2027-01-05T12:00:00Z', running: false, newer: true,
        notes: '## Added\n- **Restart** from the account menu\n- See [the guide](https://example.com/guide) for `docker`' },
      { version: '0.9.0', url: 'https://github.com/mrjustinstudio/requestarr/releases/tag/v0.9.0',
        published_at: '2026-12-20T12:00:00Z', running: true, newer: false, notes: '' },
    ],
  };

  it('Status shows the health checks with a way to fix each, and the old address still opens it', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/info': INFO,
      'GET /api/system/badge': { problems: 2, update: true, count: 3 },
    });
    renderAt('/settings/status');
    expect(await screen.findByRole('heading', { level: 1, name: 'System' })).toBeInTheDocument();
    const health = await screen.findByRole('region', { name: 'Health' });
    expect(within(health).getByText('3 things need a look.')).toBeInTheDocument();
    const checks = within(health).getAllByRole('listitem');
    expect(checks[0]).toHaveTextContent('Database: fine');
    expect(within(checks[0]).queryByRole('link')).not.toBeInTheDocument();
    expect(within(checks[1]).getByRole('link', { name: 'How to fix: Free space' })).toHaveAttribute('href', 'https://wiki.mrjustin.studio/requestarr/install');
    expect(within(checks[2]).getByRole('link', { name: 'How to fix: Tasks' })).toHaveAttribute('href', '/system/tasks');
    // An app that stopped answering: since when, and Connections to put it right.
    expect(checks[3]).toHaveTextContent("Can't reach Sonarr.");
    expect(checks[3]).toHaveTextContent('Since 2:10 PM');
    expect(within(checks[3]).getByRole('link', { name: 'How to fix: Sonarr' })).toHaveAttribute('href', '/settings/connections');
    const about = screen.getByRole('region', { name: 'About' });
    expect(within(about).getByText(/database schema 2/)).toBeInTheDocument();
    expect(within(about).getByText('5.1 MB')).toBeInTheDocument();
    expect(within(about).getByText('Python 3.15.0 on Linux · in Docker')).toBeInTheDocument();
    expect(within(about).getByRole('link', { name: "What's new" })).toHaveAttribute('href', '/system/updates');
    // The sidebar's System link counts what needs a look; Settings no longer has these tabs.
    expect(await screen.findAllByRole('link', { name: 'System, 3 need a look' })).not.toHaveLength(0);
    expect(screen.getByRole('link', { name: 'Status' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('navigation', { name: 'Settings sections' })).not.toBeInTheDocument();
  });

  it('Status copies diagnostics, or shows them where the browser can\'t copy', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/info': INFO,
      'GET /api/system/badge': { problems: 0, update: false, count: 0 },
      'GET /api/system/diagnostics': { text: 'Requestarr diagnostics, made now\n' },
    });
    renderAt('/system/status');
    const user = userEvent.setup();
    // After setup, which puts in its own clipboard.
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    await user.click(await screen.findByRole('button', { name: 'Copy diagnostics' }));
    expect(await screen.findByText('Diagnostics copied. Paste them into your bug report.')).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith('Requestarr diagnostics, made now\n');
    // No clipboard (an http:// address): the report to copy by hand.
    writeText.mockImplementation(() => Promise.reject(new Error('not allowed')));
    await user.click(screen.getByRole('button', { name: 'Copy diagnostics' }));
    const box = await screen.findByLabelText("This browser can't copy here. Select it all and copy it:");
    expect(box).toHaveValue('Requestarr diagnostics, made now\n');
    // The keyboard (and a screen reader) lands on it.
    await waitFor(() => expect(box).toHaveFocus());
    delete navigator.clipboard;
  });

  it('Tasks lists what runs by itself and runs one now', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/info?checks=false': {
        ...INFO,
        checks: null,
        jobs: [...INFO.jobs, { key: 'update', label: 'Look for a new version', every_seconds: 86400, on: true,
          running: false, last_start: '2026-12-28T09:00:00+00:00', last_end: '2026-12-28T09:00:01+00:00',
          last_ok: true, last_error: null, next_at: '2026-12-29T09:00:00+00:00' }],
      },
      'POST /api/system/jobs/backup/run': () => reply(202, { started: 'backup' }),
    });
    renderAt('/system/tasks');
    const tasks = await screen.findByRole('region', { name: 'Tasks' });
    expect(within(tasks).getByText('Every 5 minutes')).toBeInTheDocument();
    expect(within(tasks).getByText('failed: Sonarr took too long')).toBeInTheDocument();
    expect(within(tasks).getByText('Not run yet')).toBeInTheDocument();
    // The version check keeps its last answer, so its row says GitHub couldn't be reached.
    expect(within(tasks).getByText("failed: GitHub couldn't be reached.")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(tasks).getByRole('button', { name: 'Run now: Daily backup' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/system/jobs/backup/run' && i.method === 'POST')).toBe(true),
    );
    // Run now waits a moment for the task before it lets go of the buttons.
    await waitFor(() => expect(within(tasks).getByRole('button', { name: 'Refresh' })).toBeEnabled(), { timeout: 4000 });
  });

  it('Updates lists every version with its notes, as text, and turns the check off', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/updates': UPDATES,
      'PUT /api/system/update': () => reply(200, { ...INFO.update, on: false }),
      'POST /api/system/update/check': () => reply(200, INFO.update),
    });
    renderAt('/system/updates');
    const versions = await screen.findByRole('region', { name: 'Versions' });
    const [newest, mine] = within(versions).getAllByRole('listitem').filter((li) => li.parentElement.getAttribute('aria-label') === 'Versions');
    expect(within(newest).getByRole('heading', { name: 'Requestarr 1.0.0' })).toBeInTheDocument();
    expect(within(newest).getByText('New')).toBeInTheDocument();
    expect(within(newest).getByText('Restart').tagName).toBe('STRONG');
    expect(within(newest).getByText('docker').tagName).toBe('CODE');
    // A link in the notes shows as its words only.
    expect(within(newest).getByText(/See the guide for/)).toBeInTheDocument();
    expect(within(newest).queryByRole('link', { name: 'the guide' })).not.toBeInTheDocument();
    expect(within(newest).getByRole('link', { name: 'Requestarr 1.0.0 on GitHub' })).toHaveAttribute('href', UPDATES.releases[0].url);
    expect(within(mine).getByText("You're on this one")).toBeInTheDocument();
    expect(within(mine).getByText('No notes for this version.')).toBeInTheDocument();
    const updates = screen.getByRole('region', { name: 'Updates' });
    expect(within(updates).getByText(/This server runs Requestarr 0.9.0/)).toHaveTextContent('Requestarr 1.0.0 is out.');
    expect(within(updates).queryByRole('link', { name: "What's new" })).not.toBeInTheDocument();
    expect(within(updates).getByText('docker compose pull && docker compose up -d')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(updates).getByRole('button', { name: 'Look now' }));
    expect(await screen.findByText('Checked for new versions.')).toBeInTheDocument();
    await user.click(within(updates).getByLabelText('Look for new versions once a day'));
    await waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/system/update')).toEqual({ on: false }));
  });

  it('Updates marks a beta, which a server on a beta is offered', async () => {
    const beta = { version: '1.1.0-beta.1', url: 'https://github.com/mrjustinstudio/requestarr/releases/tag/v1.1.0-beta.1',
      published_at: '2027-01-09T12:00:00Z', running: false, newer: true, prerelease: true, notes: '' };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/updates': { ...UPDATES, releases: [beta, ...UPDATES.releases] },
    });
    renderAt('/system/updates');
    const versions = await screen.findByRole('region', { name: 'Versions' });
    const [newest, full] = within(versions).getAllByRole('listitem').filter((li) => li.parentElement.getAttribute('aria-label') === 'Versions');
    expect(within(newest).getByRole('heading', { name: 'Requestarr 1.1.0-beta.1' })).toBeInTheDocument();
    expect(within(newest).getByText('Beta')).toBeInTheDocument();
    expect(within(newest).getByText('New')).toBeInTheDocument();
    expect(within(full).queryByText('Beta')).not.toBeInTheDocument();
  });

  it('Events says what happened in words, by area, and pages back', async () => {
    const page1 = {
      events: [
        { id: 9, at: '2026-12-29T10:00:00+00:00', who: 'Boss', action: 'settings.save', target: 'photos' },
        { id: 8, at: '2026-12-29T09:00:00+00:00', who: null, action: 'user.add', target: 'pal' },
        { id: 7, at: '2026-12-29T08:00:00+00:00', who: 'Boss', action: 'user.turn_off', target: null },
        { id: 6, at: '2026-12-29T07:00:00+00:00', who: null, action: 'user.lost_access', target: 'kid' },
        { id: 5, at: '2026-12-29T06:00:00+00:00', who: 'Boss', action: 'user.change', target: null },
        { id: 4, at: '2026-12-29T05:00:00+00:00', who: 'Boss', action: 'freeup.free', target: 'Lost (2004)|2' },
        { id: 3, at: '2026-12-29T04:00:00+00:00', who: 'Boss', action: 'connection.save', target: 'email' },
      ],
      more: true,
      kept_days: 90,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/badge': { problems: 0, update: false, count: 0 },
      'GET /api/system/events': page1,
      'GET /api/system/events?before=3': {
        events: [{ id: 2, at: '2026-12-28T07:00:00+00:00', who: 'Boss', action: 'setup.admin', target: null }],
        more: false,
        kept_days: 90,
      },
      'GET /api/system/events?area=key': { events: [], more: false, kept_days: 90 },
    });
    renderAt('/system/events');
    const region = await screen.findByRole('region', { name: 'Events' });
    expect(await within(region).findByText('Boss changed the settings: photo badges.')).toBeInTheDocument();
    // A deleted user's name is gone on the server; the page says so.
    expect(within(region).getByText('A deleted user added the user pal.')).toBeInTheDocument();
    expect(within(region).getByText('Boss turned off a deleted user.')).toBeInTheDocument();
    expect(within(region).getByText('kid was turned off: their media server account lost access.')).toBeInTheDocument();
    expect(within(region).getByText('Boss changed a user that was later deleted.')).toBeInTheDocument();
    expect(within(region).getByText('Boss freed up the space Lost (2004), Season 2 took.')).toBeInTheDocument();
    expect(within(region).getByText('Boss saved the Email connection.')).toBeInTheDocument();
    expect(within(region).getByRole('table', { name: 'Events' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Events' })).toHaveAttribute('aria-current', 'page');
    fireEvent.click(within(region).getByRole('button', { name: 'Show older' }));
    expect(await within(region).findByText('Boss set up Requestarr and became its first admin.')).toBeInTheDocument();
    expect(within(region).queryByRole('button', { name: 'Show older' })).not.toBeInTheDocument();
    fireEvent.change(within(region).getByRole('combobox', { name: 'Show' }), { target: { value: 'key' } });
    expect(await within(region).findByText('Nothing has happened yet.')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/system/events?area=key')).toBe(true);
  });

  it('the old Logs address opens System, Logs', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/logs': { entries: [{ id: 1, time: '2026-12-29T10:00:00', level: 'INFO', logger: 'requestarr', message: 'Started' }] },
    });
    renderAt('/logs');
    expect(await screen.findByText('Started')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Logs' })).toHaveAttribute('aria-current', 'page');
  });

  it('System, Logs shows older lines, clears the list after asking, and offers the log files', async () => {
    const line = (id, message) => ({ id, time: '2026-12-29T10:00:00', level: 'INFO', logger: 'requestarr', message });
    let lines = { entries: [line(9, 'Newest line')], has_more: true };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/logs': () => reply(200, lines),
      'GET /api/system/logs?before_id=9': { entries: [line(3, 'Older line')], has_more: false },
      'GET /api/system/logs/files': {
        folder: '/data/logs',
        files: [{ name: 'requestarr.log', size: 2048, modified: '2026-12-29T10:00:00+00:00' }],
      },
      'DELETE /api/system/logs': () => {
        lines = { entries: [], has_more: false };
        return reply(200, { cleared: 2 });
      },
    });
    renderAt('/system/logs');
    const user = userEvent.setup();
    expect(await screen.findByText('Newest line')).toBeInTheDocument();
    const file = await screen.findByRole('link', { name: 'Download requestarr.log' });
    expect(file).toHaveAttribute('href', '/api/system/logs/files/requestarr.log');
    expect(within(screen.getByRole('list', { name: 'Log files' })).getByText('2.0 KB')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Show older' }));
    expect(await screen.findByText('Older line')).toBeInTheDocument();
    expect(screen.getByText('Newest line')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show older' })).not.toBeInTheDocument();

    // Clear asks first; Cancel leaves the list alone.
    await user.click(screen.getByRole('button', { name: 'Clear' }));
    const dialog = await screen.findByRole('alertdialog', { name: 'Clear the log list?' });
    expect(dialog).toHaveTextContent('The log files are kept.');
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'DELETE')).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Clear' }));
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Clear' }));
    expect(await screen.findByText('Nothing logged yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Download requestarr.log' })).toBeInTheDocument();
    // Focus doesn't drop to the page when Clear's own button goes quiet.
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Logs', level: 2 })).toHaveFocus());
  });

  it('System, Logs drops a late Show older reply once the level changes, and says when log files are off', async () => {
    const line = (id, level, message) => ({ id, time: '2026-12-29T10:00:00+00:00', level, logger: 'requestarr', message });
    let answerOlder;
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/system/logs': { entries: [line(9, 'INFO', 'Newest line')], has_more: true },
      'GET /api/system/logs?before_id=9': () => new Promise((resolve) => { answerOlder = resolve; }),
      'GET /api/system/logs?level=ERROR': { entries: [line(8, 'ERROR', 'Only the error')], has_more: false },
      'GET /api/system/logs/files': { folder: null, files: [] },
    });
    renderAt('/system/logs');
    const user = userEvent.setup();
    expect(await screen.findByText('Newest line')).toBeInTheDocument();
    expect(await screen.findByText("Log files are off: Requestarr can't write in its data folder.")).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Show older' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'Level' }), 'ERROR');
    expect(await screen.findByText('Only the error')).toBeInTheDocument();
    // The older lines of every level come too late: they're dropped.
    answerOlder(await reply(200, { entries: [line(3, 'INFO', 'Old info line')], has_more: false }));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText('Old info line')).not.toBeInTheDocument();
    expect(screen.getByText('Only the error')).toBeInTheDocument();
    expect(screen.queryByText('Newest line')).not.toBeInTheDocument();
  });

  it('shows admins a banner for a newer release, until they hide it', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/system/update': INFO.update,
      'GET /api/requests/mine?show=all&sort=new': minePage([]),
    });
    localStorage.removeItem('requestarr.update-dismissed');
    renderAt('/requests');
    const banner = await screen.findByText(/Requestarr 1.0.0 is out/);
    expect(banner).toHaveTextContent('You have 0.9.0');
    expect(within(banner).getByRole('link', { name: "What's new" })).toHaveAttribute('href', '/system/updates');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Hide until the next version' }));
    expect(screen.queryByText(/Requestarr 1.0.0 is out/)).not.toBeInTheDocument();
    expect(localStorage.getItem('requestarr.update-dismissed')).toBe('1.0.0');
  });

  it("doesn't ask for new versions for people who aren't admins", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/requests/mine?show=all&sort=new': minePage([]),
    });
    renderAt('/requests');
    await screen.findByRole('heading', { name: /My requests/ });
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/system/update')).toBe(false);
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/system/badge')).toBe(false);
    expect(screen.queryByRole('link', { name: /^System/ })).not.toBeInTheDocument();
  });
});

describe('Admin keys', () => {
  it('makes an admin key that says who it acts as', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/apps': [],
      'POST /api/settings/apps': () =>
        reply(201, {
          id: 5, name: 'Dashboard', prefix: 'rqa_wxyz', scope: 'admin', acts_as: 'Boss', created_at: null,
          last_used_at: null, key: 'rqa_wxyz-made-up-admin-key',
        }),
    });
    renderAt('/settings/apps');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('radio', { name: 'Admin key' }));
    await user.type(screen.getByLabelText('App name'), 'Dashboard');
    await user.click(screen.getByRole('button', { name: 'Make a key' }));
    expect(await screen.findByText('rqa_wxyz-made-up-admin-key')).toBeInTheDocument();
    expect(screen.getByText(/Copy this admin key for Dashboard/)).toBeInTheDocument();
    expect(screen.getByText('admin key, acts as Boss')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/apps')).toEqual({ name: 'Dashboard', scope: 'admin' });
  });
});

describe('Webhooks', () => {
  const CHOICES = {
    kinds: ['discord', 'ntfy', 'webhook'],
    events: [
      { event: 'request_new', label: 'A new request waits for approval' },
      { event: 'request_ready', label: 'A request is ready' },
    ],
    placeholders: [{ name: 'subject', about: "The alert's first line" }],
    default_template: '{\n  "subject": "{{subject}}"\n}',
  };
  const discord = {
    id: 3, kind: 'discord', name: 'Family Discord', url_hint: 'https://discord.com/…', secret_set: false,
    template: null, events: ['request_ready'], enabled: true, last_sent_at: '2026-12-27T10:00:00+00:00',
    last_ok: false, last_error: 'Discord says there\'s nothing at that address (404). Was it deleted?',
  };

  it('adds a Discord target with the alerts ticked', async () => {
    const made = { ...discord, id: 4, events: ['request_new'], last_sent_at: null, last_ok: null, last_error: null };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': { targets: [], ...CHOICES },
      'POST /api/settings/webhooks/test': { ok: true, detail: 'Sent. Look in Family Discord.' },
      'POST /api/settings/webhooks': () => reply(201, made),
    });
    renderAt('/settings/webhooks');
    expect(await screen.findByText('None yet.')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Add one' }));
    const form = screen.getByRole('dialog', { name: 'Add a webhook' });
    expect(within(form).getByLabelText('Where to send')).toHaveFocus();
    await user.type(within(form).getByLabelText('Name'), 'Family Discord');
    await user.type(within(form).getByLabelText('Discord webhook address'), 'https://discord.com/api/webhooks/1/x');
    await user.click(within(form).getByLabelText('A request is ready'));
    expect(within(form).queryByLabelText('JSON to send')).not.toBeInTheDocument();
    // Test sends to what's typed, before it's saved.
    await user.click(within(form).getByRole('button', { name: 'Test' }));
    expect(await within(form).findByText('Sent. Look in Family Discord.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/webhooks/test')).toEqual({
      name: 'Family Discord', kind: 'discord', url: 'https://discord.com/api/webhooks/1/x',
    });
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(await screen.findByText('Nothing sent yet')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/webhooks')).toEqual({
      kind: 'discord', name: 'Family Discord', url: 'https://discord.com/api/webhooks/1/x', events: ['request_new'],
    });
  });

  it('shows the last failure, tests it, and edits without sending the saved address', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': { targets: [discord], ...CHOICES },
      'POST /api/settings/webhooks/3/test': () =>
        reply(200, { ok: true, detail: 'Sent. Look in Family Discord.', target: { ...discord, last_ok: true, last_error: null } }),
      'PATCH /api/settings/webhooks/3': () => reply(200, { ...discord, name: 'House', last_ok: true, last_error: null }),
    });
    renderAt('/settings/webhooks');
    expect(await screen.findByText(/failed: Discord says/)).toBeInTheDocument();
    expect(screen.getByText('A request is ready')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Send Family Discord a test' }));
    expect(await screen.findByText('Sent. Look in Family Discord.')).toBeInTheDocument();
    expect(screen.getByText('worked')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Family Discord' }));
    const form = screen.getByRole('dialog', { name: 'Edit Family Discord' });
    expect(within(form).getByLabelText('Discord webhook address')).toHaveAttribute(
      'placeholder', 'Saved (hidden): https://discord.com/…. Type a new one to change it.',
    );
    const name = within(form).getByLabelText('Name');
    await user.clear(name);
    await user.type(name, 'House');
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('House')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PATCH', '/api/settings/webhooks/3')).toEqual({ name: 'House', events: ['request_ready'] });
  });

  it('removes a saved token only on Save, and shows the server says to type it again', async () => {
    const home = {
      id: 5, kind: 'webhook', name: 'Home', url_hint: 'https://hooks.example.test/…', secret_set: true,
      template: CHOICES.default_template, events: ['request_ready'], enabled: true, last_sent_at: null, last_ok: null, last_error: null,
    };
    let patches = 0;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': { targets: [home], ...CHOICES },
      'PATCH /api/settings/webhooks/5': (init) => {
        patches += 1;
        const body = JSON.parse(init.body);
        if (body.url && !('secret' in body)) {
          return reply(422, { detail: 'Type the token again: the address changed, and the saved token only goes to the address it was typed for.' });
        }
        return reply(200, { ...home, secret_set: !('secret' in body && body.secret === '') });
      },
    });
    renderAt('/settings/webhooks');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Edit Home' }));
    let form = screen.getByRole('dialog', { name: 'Edit Home' });
    await user.click(within(form).getByRole('button', { name: 'Remove the saved one' }));
    expect(within(form).getByText('It goes when you press Save.')).toBeInTheDocument();
    // Cancel keeps it: nothing was sent.
    await user.click(within(form).getByRole('button', { name: 'Cancel' }));
    expect(patches).toBe(0);
    await user.click(screen.getByRole('button', { name: 'Edit Home' }));
    form = screen.getByRole('dialog', { name: 'Edit Home' });
    expect(within(form).queryByText('It goes when you press Save.')).not.toBeInTheDocument();
    // A new address with the saved token: the server's sentence shows in the window.
    await user.type(within(form).getByLabelText(/Address/), 'https://elsewhere.example.test/catch');
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent('Type the token again: the address changed');
    await user.clear(within(form).getByLabelText(/Address/));
    await user.click(within(form).getByRole('button', { name: 'Remove the saved one' }));
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    const patched = fetchMock.mock.calls.filter(([u, i]) => u === '/api/settings/webhooks/5' && i?.method === 'PATCH');
    expect(patched).toHaveLength(2);
    expect(JSON.parse(patched[1][1].body)).toMatchObject({ secret: '' });
    expect(JSON.parse(patched[1][1].body)).not.toHaveProperty('url');
  });

  it('a webhook gets the JSON box and its placeholders', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': { targets: [], ...CHOICES },
    });
    renderAt('/settings/webhooks');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Add one' }));
    await user.selectOptions(screen.getByLabelText('Where to send'), 'webhook');
    expect(screen.getByLabelText('JSON to send')).toHaveValue(CHOICES.default_template);
    expect(screen.getByLabelText('Authorization header (optional)')).toBeInTheDocument();
    expect(screen.getByText('{{subject}}')).toBeInTheDocument();
  });

  it('adds Telegram with its chat and bot token', async () => {
    const made = {
      id: 4, kind: 'telegram', name: 'Family chat', url_hint: 'chat …7890', secret_set: true, template: null,
      events: ['request_ready'], enabled: true, last_sent_at: null, last_ok: null, last_error: null,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': { targets: [], ...CHOICES },
      'POST /api/settings/webhooks': () => reply(201, made),
    });
    renderAt('/settings/webhooks');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Add one' }));
    const form = screen.getByRole('dialog', { name: 'Add a webhook' });
    await user.selectOptions(within(form).getByLabelText('Where to send'), 'telegram');
    await user.type(within(form).getByLabelText('Name'), 'Family chat');
    await user.type(within(form).getByLabelText('Chat ID'), '-1001234567890');
    for (const e of CHOICES.events.slice(1)) await user.click(within(form).getByLabelText(e.label));
    const save = within(form).getByRole('button', { name: 'Save' });
    expect(save).toBeDisabled();
    await user.type(within(form).getByLabelText('Bot token'), '123456789:AAtoken');
    await user.click(save);
    expect(bodyOf(fetchMock, 'POST', '/api/settings/webhooks')).toEqual({
      kind: 'telegram', name: 'Family chat', url: '-1001234567890', secret: '123456789:AAtoken',
      events: [CHOICES.events[0].event],
    });
    expect(await screen.findByText(/Telegram · chat …7890/)).toBeInTheDocument();
  });

  it('adds Pushbullet with no channel', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': { targets: [], ...CHOICES },
      'POST /api/settings/webhooks': () => reply(201, {
        id: 5, kind: 'pushbullet', name: 'Me', url_hint: 'your devices', secret_set: true, template: null,
        events: CHOICES.events.map((e) => e.event), enabled: true, last_sent_at: null, last_ok: null, last_error: null,
      }),
    });
    renderAt('/settings/webhooks');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Add one' }));
    const form = screen.getByRole('dialog', { name: 'Add a webhook' });
    await user.selectOptions(within(form).getByLabelText('Where to send'), 'pushbullet');
    await user.type(within(form).getByLabelText('Name'), 'Me');
    await user.type(within(form).getByLabelText('Access token'), 'o.abc123abc123abc123');
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(bodyOf(fetchMock, 'POST', '/api/settings/webhooks')).toMatchObject({ kind: 'pushbullet', url: '' });
    expect(await screen.findByText(/Pushbullet · your devices/)).toBeInTheDocument();
  });
});

describe('Changing a request', () => {
  const show = {
    id: 7, kind: 'tv', title: 'Bluey', year: 2018, status: 'pending', user: 'kid', seasons: [2], error: null,
    editable: true, quality_profile_id: null, root_folder: null,
  };
  const seasons = [
    { number: 1, chosen: false, free: false, state: 'available' },
    { number: 2, chosen: true, free: true, state: 'chosen' },
    { number: 3, chosen: false, free: true, state: 'none' },
  ];

  it('lets the person who asked change the seasons on My requests', async () => {
    let saved = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: () => reply(200, minePage([saved ? { ...show, seasons: [2, 3] } : show])),
      'GET /api/requests/7/edit': { id: 7, kind: 'tv', title: 'Bluey', seasons, quality_profile_id: null, root_folder: null },
      'PATCH /api/requests/7': () => { saved = true; return reply(200, { ...show, seasons: [2, 3] }); },
    });
    renderAt('/requests');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Change the seasons of Bluey' }));
    const form = await screen.findByRole('form', { name: 'Change Bluey' });
    expect(within(form).getByLabelText(/Season 1/)).toBeDisabled();
    expect(within(form).getByText('(on the server)')).toBeInTheDocument();
    expect(within(form).getByLabelText(/Season 2/)).toBeChecked();
    // Profiles and folders are for admins and request managers.
    expect(within(form).queryByLabelText('Quality profile')).not.toBeInTheDocument();
    await user.click(within(form).getByLabelText(/Season 3/));
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Changed Bluey.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PATCH', '/api/requests/7')).toEqual({ seasons: [2, 3] });
    expect(screen.queryByRole('form', { name: 'Change Bluey' })).not.toBeInTheDocument();
  });

  it("won't save with no seasons ticked", async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([show]),
      'GET /api/requests/7/edit': { id: 7, kind: 'tv', title: 'Bluey', seasons, quality_profile_id: null, root_folder: null },
    });
    renderAt('/requests');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Change the seasons of Bluey' }));
    const form = await screen.findByRole('form', { name: 'Change Bluey' });
    await user.click(await within(form).findByLabelText(/Season 2/));
    expect(within(form).getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('lets an admin pick the profile and folder on Approvals', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [show],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      'GET /api/requests/7/edit': {
        id: 7, kind: 'tv', title: 'Bluey', seasons, quality_profile_id: null, root_folder: null,
        quality_profiles: [{ id: 4, name: 'HD-1080p' }, { id: 7, name: 'Space saver' }],
        root_folders: ['/tv', '/anime'], default_quality_profile_id: 7, default_root_folder: '/tv',
      },
      'PATCH /api/requests/7': { ...show, quality_profile_id: 4, root_folder: '/anime' },
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Change Bluey' }));
    const form = await screen.findByRole('form', { name: 'Change Bluey' });
    const profile = await within(form).findByLabelText('Quality profile');
    expect([...profile.options].map((o) => o.textContent)).toEqual(["Settings' choice (Space saver)", 'HD-1080p', 'Space saver']);
    expect([...within(form).getByLabelText('Folder').options].map((o) => o.textContent)).toEqual(["Settings' choice (/tv)", '/tv', '/anime']);
    await user.selectOptions(profile, '4');
    await user.selectOptions(within(form).getByLabelText('Folder'), '/anime');
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/requests/7')).toEqual({
      seasons: [2], quality_profile_id: 4, root_folder: '/anime',
    }));
  });

  it('shows Approvals to a request manager but not Settings or Profiles', async () => {
    const mia = { id: 3, username: 'mia', display_name: null, is_admin: false, can_manage: true, must_change_password: false };
    mockFetch({
      'GET /api/auth/status': status(mia),
      'GET /api/requests?status=pending': [show],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
    });
    renderAt('/approvals');
    expect(await screen.findByText('Waiting for you')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: /Approvals/ }).length).toBeGreaterThan(0);
    expect(screen.queryByRole('link', { name: /Settings/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Users/ })).not.toBeInTheDocument();
  });
});

describe('Profile roles and auto-approve', () => {
  const limits = { movie: null, tv: null, book: null, game: null, comic: null };
  const sam = {
    id: 5, username: 'sam', display_name: null, role: 'user', role_id: 2, role_name: 'User', is_admin: false,
    can_manage: false, is_active: true, must_change_password: false, has_password: true, auto_approve: false,
    auto_approve_kinds: ['tv'], auto_approve_own: true, limits, role_limits: { ...limits, movie: 4 },
  };

  it('picks a role and the kinds that approve themselves', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': [{ ...boss, role: 'admin', is_active: true, has_password: true, auto_approve: true, auto_approve_kinds: [], limits }, sam],
      'GET /api/roles': ROLES_REPLY,
      'PATCH /api/users/5': { ...sam },
      'POST /api/users': { ...sam, id: 6 },
    });
    renderAt('/users');
    const user = userEvent.setup();
    const kinds = await screen.findByRole('group', { name: 'Approved without asking for sam' });
    expect(within(kinds).getByLabelText('TV seasons')).toBeChecked();
    await user.click(within(kinds).getByLabelText('Movies'));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/users/5')).toEqual({ auto_approve_kinds: ['movie', 'tv'] }));
    expect(screen.getByText('Their own requests approve themselves.')).toBeInTheDocument();

    fetchMock.mockClear();
    await user.click(screen.getByRole('checkbox', { name: 'Approve as User does, for sam' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/users/5')).toEqual({ auto_approve_kinds: null }));

    fetchMock.mockClear();
    const role = screen.getByLabelText('Role for sam');
    expect([...role.options].map((o) => o.textContent)).toEqual(['Request manager', 'User', 'Kids', 'Admin']);
    expect(role).toHaveValue('2');
    await user.selectOptions(role, 'Kids');
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/users/5')).toEqual({ role_id: 3 }));
    fetchMock.mockClear();
    await user.selectOptions(role, 'Admin');
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/users/5')).toEqual({ role: 'admin' }));

    await user.click(screen.getByRole('button', { name: 'Limits' }));
    expect(screen.getByLabelText('Movies limit for sam')).toHaveAttribute('placeholder', 'Role: 4');

    await user.type(screen.getByLabelText('New user name'), 'newbie');
    await user.type(screen.getByLabelText('First password'), 'first password 1');
    expect(screen.getByLabelText('Role')).toHaveValue('2');
    await user.selectOptions(screen.getByLabelText('Role'), 'Kids');
    await user.click(screen.getByRole('button', { name: 'Add user' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/users')).toEqual({
      username: 'newbie', password: 'first password 1', role_id: 3,
    }));
  });

  it('says what a role does', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': [sam],
      'GET /api/roles': ROLES_REPLY,
    });
    renderAt('/users');
    const user = userEvent.setup();
    expect(await screen.findByText(/Their requests wait for approval/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Role'), 'Request manager');
    expect(screen.getByText(/Approves everyone's requests, and their own approve themselves/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Role'), 'Kids');
    expect(screen.getByText(/Asks for movies\./)).toBeInTheDocument();
  });
});

describe('Admin work a role can do', () => {
  const RIGHTS = {
    approve: false, see_others: false, report: true, better: true, free: true, along: true,
    problems: false, users: false, settings: false,
  };
  const limits = { movie: null, tv: null, book: null, game: null, comic: null };

  it('gives a settings role only the shared Settings sections', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS, settings: true } }),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
    });
    renderAt('/settings');
    const pages = await screen.findByRole('navigation', { name: 'Settings pages' });
    expect(within(pages).getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
      '/settings/requests', '/settings/connections', '/settings/email', '/settings/webhooks',
    ]);
    await userEvent.setup().click(within(pages).getByRole('link', { name: /^Connections/ }));
    expect(await screen.findByRole('button', { name: 'Set up TMDB' })).toBeInTheDocument();
    expect([...screen.getByLabelText('Settings section').options].map((o) => o.textContent)).toEqual([
      'Requests', 'Connections', 'Email', 'Webhooks',
    ]);
    expect(screen.getByRole('link', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument();
  });

  it('tells a settings role which Settings sections only admins open', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS, settings: true } }),
      'GET /api/alerts/count': { unread: 0 },
    });
    renderAt('/settings/roles');
    expect(await screen.findByRole('heading', { name: 'Only admins can open Settings > Roles' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go home' })).toBeInTheDocument();
  });

  it.each(['/settings/backups', '/settings/status'])('tells a settings role %s is part of System', async (path) => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS, settings: true } }),
      'GET /api/alerts/count': { unread: 0 },
    });
    renderAt(path);
    expect(await screen.findByRole('heading', { name: 'Only admins can open System' })).toBeInTheDocument();
  });

  it('lets a profile manager change profiles that are not admins, with roles no bigger than theirs', async () => {
    const helper = { ...kid, id: 7, username: 'helper', rights: { ...RIGHTS, users: true } };
    const sam = {
      id: 5, username: 'sam', display_name: null, role: 'user', role_id: 2, role_name: 'User', is_admin: false,
      can_manage: false, is_active: true, must_change_password: false, has_password: true, auto_approve: false,
      auto_approve_kinds: [], auto_approve_own: false, limits, role_limits: limits,
    };
    const roles = {
      ...ROLES_REPLY,
      roles: ROLES_REPLY.roles.map((r) => ({ ...r, givable: r.key !== 'manager' })),
    };
    mockFetch({
      'GET /api/auth/status': status(helper),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': [
        { ...boss, role: 'admin', role_name: 'Admin', is_active: true, has_password: true, limits },
        { ...helper, role: 'user', role_id: 2, role_name: 'User', is_active: true, has_password: true, limits },
        sam,
      ],
      'GET /api/roles': roles,
    });
    renderAt('/users');
    const role = await screen.findByLabelText('Role for sam');
    expect([...role.options].map((o) => o.textContent)).toEqual(['User', 'Kids']);
    // Admins' profiles and their own are only to look at.
    expect(screen.queryByLabelText('Role for Boss')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Role for helper')).not.toBeInTheDocument();
    expect([...screen.getByLabelText('Role').options].map((o) => o.textContent)).toEqual(['User', 'Kids']);
  });

  it('lets a role that handles problem reports answer them', async () => {
    const fixer = { ...kid, rights: { ...RIGHTS, problems: true } };
    const report = {
      id: 3, type: 'audio', type_label: 'Wrong language', note: null, status: 'open', answer: null,
      kind: 'movie', title: 'The Matrix', year: 1999, poster: null, platform_name: null, request_id: 5,
      user_id: 9, user: 'sam', resolved_by: null, created_at: '2026-12-10T18:00:00+00:00', resolved_at: null,
      at_time: null, season: null, episode: null, where: null, fix: null, fix_at: null, fix_detail: null,
      can_fix: { replace: false, search: false, why: null },
    };
    mockFetch({
      'GET /api/auth/status': status(fixer),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/problems?status=open': [report],
    });
    renderAt('/problems');
    expect(await screen.findByRole('heading', { name: 'Problems' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Note about The Matrix')).toBeInTheDocument();
  });
});

describe('Roles', () => {
  it('hides explicit podcasts for a role that asks for podcasts, with what the label means', async () => {
    const teensReply = {
      roles: [roleOf({ id: 3, name: 'Kids', kinds: ['movie'] }), roleOf({ id: 4, name: 'Teens', kinds: ['movie', 'podcast'] })],
      kinds: ['movie', 'podcast'],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/roles': teensReply,
      'PATCH /api/roles/4': (init) => reply(200, { ...teensReply.roles[1], ...JSON.parse(init.body) }),
    });
    renderAt('/settings/roles');
    const user = userEvent.setup();
    const teens = await screen.findByRole('region', { name: 'Teens role' });
    const kids = screen.getByRole('region', { name: 'Kids role' });
    // Only a role that asks for podcasts has it.
    expect(within(kids).queryByLabelText('Hide explicit podcasts (Kids)')).toBeNull();
    const hide = within(teens).getByLabelText('Hide explicit podcasts (Teens)');
    expect(hide).not.toBeChecked();
    expect(within(teens).getByText("Uses the podcast's own label. Many ordinary shows are marked explicit for swearing.")).toBeInTheDocument();
    await user.click(hide);
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/roles/4').hide_explicit).toBe(true));
  });

  it('lists the roles and changes one', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/roles': ROLES_REPLY,
      'PATCH /api/roles/3': (init) => reply(200, { ...ROLES_REPLY.roles[2], ...JSON.parse(init.body) }),
      'POST /api/roles': (init) => reply(201, roleOf({ id: 4, name: JSON.parse(init.body).name })),
      'DELETE /api/roles/3': () => reply(409, { detail: '1 user has the Kids role. Give them another role first.' }),
    });
    renderAt('/settings/roles');
    const user = userEvent.setup();
    const kids = await screen.findByRole('region', { name: 'Kids role' });
    // Only the kinds that are set up are offered.
    const asks = within(kids).getByRole('group', { name: 'Can search for and ask for' });
    expect(within(asks).getAllByRole('checkbox').map((c) => c.getAttribute('aria-label'))).toEqual([
      'Movies: Can search for and ask for (Kids)', 'TV: Can search for and ask for (Kids)', 'Books: Can search for and ask for (Kids)',
    ]);
    await user.click(within(asks).getByLabelText('TV: Can search for and ask for (Kids)'));
    await user.click(within(kids).getByLabelText('Report a problem (Kids)'));
    await user.type(within(kids).getByLabelText('Movies limit for Kids'), '2');
    await user.click(within(kids).getByLabelText('Movies: Approved without asking (Kids)'));
    await user.click(within(kids).getByLabelText('Pick the server, quality profile and folder when asking for movies and shows (Kids)'));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/roles/3')).toEqual({
      name: 'Kids', kinds: ['movie', 'tv'], auto_kinds: ['movie'],
      limits: { movie: 2, tv: null, book: null, game: null, comic: null, music: null, manga: null, magazine: null, podcast: null, youtube: null, subtitles: null },
      approve: false, see_others: false, report: true, better: true, free: true, along: true, advanced: true,
      problems: false, users: false, settings: false, four_k: false, auto_4k_kinds: [], hide_explicit: false,
    }));
    expect(await screen.findByRole('button', { name: 'No changes' })).toBeDisabled();
    // Starting roles can't be removed.
    expect(within(screen.getByRole('region', { name: 'User role' })).queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument();
    // Nobody has the Kids role (counted again on Remove), so it asks; someone
    // got it in between, and the server says why it stays.
    await user.click(within(kids).getByRole('button', { name: 'Remove the Kids role' }));
    const sure = await screen.findByRole('alertdialog', { name: 'Remove the Kids role?' });
    expect(sure).toHaveAccessibleDescription('Nobody has this role, so no user changes; routing rules stop naming it.');
    await user.click(within(sure).getByRole('button', { name: 'Remove role' }));
    expect(await within(kids).findByRole('alert')).toHaveTextContent('Give them another role first.');
    await user.type(screen.getByLabelText('New role name'), 'Friends');
    await user.click(screen.getByRole('button', { name: 'Add role' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/roles')).toEqual({ name: 'Friends' }));
  });

  it('saves a role with Enter in its name box', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/roles': ROLES_REPLY,
      'PATCH /api/roles/3': (init) => reply(200, { ...ROLES_REPLY.roles[2], ...JSON.parse(init.body) }),
    });
    renderAt('/settings/roles');
    const user = userEvent.setup();
    const kids = await screen.findByRole('region', { name: 'Kids role' });
    const name = within(kids).getByLabelText('Name of the Kids role');
    await user.clear(name);
    await user.type(name, 'Little ones{Enter}');
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/roles/3')).toMatchObject({ name: 'Little ones' }));
  });

  it("doesn't ask about removing a role someone has: it says why it stays", async () => {
    // Nobody had it when the page opened; two people have it by Remove.
    let loads = 0;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/roles': () => {
        loads += 1;
        return reply(200, { ...ROLES_REPLY, roles: [ROLES_REPLY.roles[1], { ...ROLES_REPLY.roles[2], profiles: loads > 1 ? 2 : 0 }] });
      },
      'DELETE /api/roles/3': () => reply(409, { detail: '2 users have the Kids role. Give them another role first.' }),
    });
    renderAt('/settings/roles');
    const kids = await screen.findByRole('region', { name: 'Kids role' });
    await userEvent.setup().click(within(kids).getByRole('button', { name: 'Remove the Kids role' }));
    expect(await within(kids).findByRole('alert')).toHaveTextContent('2 users have the Kids role. Give them another role first.');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    // Nothing is sent: if they move off before the server checks, it would go without asking.
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/roles/3' && i?.method === 'DELETE')).toBe(false);
  });
});

describe("Where you're signed in", () => {
  const prefs = { email: null, email_alerts: false, email_events: [], choices: [], email_ready: false };
  const rows = [
    { id: 7, kind: 'web', label: 'Firefox · Windows', signed_in_at: '2026-12-30T10:00:00+00:00', last_used_at: '2026-12-30T11:00:00+00:00', current: true },
    { id: 8, kind: 'app', label: '', signed_in_at: '2026-12-29T09:00:00+00:00', last_used_at: '2026-12-30T08:00:00+00:00', current: false },
  ];

  it('lists each sign-in, signs one out, and signs out everywhere after asking', async () => {
    let out = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': () => reply(200, status(out ? null : kid)),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/auth/sign-ins': { sign_ins: rows },
      'DELETE /api/auth/sign-ins/8': { ok: true },
      'POST /api/auth/logout-everywhere': () => {
        out = true;
        return reply(200, { ok: true });
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    const list = await screen.findByRole('list', { name: "Where you're signed in" });
    expect(within(list).getByText('Firefox · Windows')).toBeInTheDocument();
    expect(within(list).getByText('This browser')).toBeInTheDocument();
    // An app with no device name yet.
    expect(within(list).getByText('The phone or TV app')).toBeInTheDocument();

    await user.click(within(list).getByRole('button', { name: 'Sign out: The phone or TV app' }));
    await waitFor(() => expect(within(list).queryByText('The phone or TV app')).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/auth/sign-ins/8' && i?.method === 'DELETE')).toBe(true);
    expect(screen.queryByRole('heading', { name: 'Sign in' })).not.toBeInTheDocument();
    // Said out loud, and the place on the card kept.
    expect(await screen.findByText('The phone or TV app is signed out.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: "Where you're signed in" })).toHaveFocus();
    // The list was fetched once, however often the page above drew.
    expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/auth/sign-ins' && (i?.method || 'GET') === 'GET').length).toBe(1);

    await user.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
    const sure = await screen.findByRole('alertdialog', { name: 'Sign out everywhere?' });
    await user.click(within(sure).getByRole('button', { name: 'Sign out everywhere' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/auth/logout-everywhere' && i?.method === 'POST')).toBe(true);
  });

  it('signing out this browser from the list signs you out here', async () => {
    let out = false;
    mockFetch({
      'GET /api/auth/status': () => reply(200, status(out ? null : kid)),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/auth/sign-ins': { sign_ins: rows },
      'DELETE /api/auth/sign-ins/7': () => {
        out = true;
        return reply(200, { ok: true });
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    const list = await screen.findByRole('list', { name: "Where you're signed in" });
    await user.click(within(list).getByRole('button', { name: 'Sign out this browser' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('goes to the sign-in page when signed out from another device meanwhile', async () => {
    let out = false;
    mockFetch({
      'GET /api/auth/status': () => reply(200, status(out ? null : kid)),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/auth/sign-ins': { sign_ins: rows },
      'DELETE /api/auth/sign-ins/8': () => {
        out = true;
        return reply(401, { detail: 'Please sign in.' });
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    const list = await screen.findByRole('list', { name: "Where you're signed in" });
    await user.click(within(list).getByRole('button', { name: 'Sign out: The phone or TV app' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('offers Try again when the list could not be loaded', async () => {
    let asked = 0;
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/auth/sign-ins': () => {
        asked += 1;
        return asked === 1 ? reply(500, { detail: 'Something went wrong.' }) : reply(200, { sign_ins: rows });
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    expect(await screen.findByText('Something went wrong.')).toHaveAttribute('role', 'alert');
    expect(screen.queryByRole('button', { name: 'Sign out everywhere' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('list', { name: "Where you're signed in" })).toBeInTheDocument();
    expect(screen.queryByText('Something went wrong.')).not.toBeInTheDocument();
  });

  it('signed in by a reverse proxy: says so, and signs out everywhere else', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/auth/sign-ins': { sign_ins: [], older_alerts: false, proxy: true },
      'POST /api/auth/logout-everywhere': { ok: true, sign_out_url: null },
    });
    renderAt('/account');
    const user = userEvent.setup();
    expect(await screen.findByText('Nothing else is signed in to your account.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
    const sure = await screen.findByRole('alertdialog', { name: 'Sign out everywhere?' });
    expect(sure).toHaveTextContent("Their alerts stop, this browser's too");
    expect(sure).not.toHaveTextContent('this one too');
    await user.click(within(sure).getByRole('button', { name: 'Sign out everywhere' }));
    expect(await screen.findByText('Everywhere else is signed out.')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Sign in' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/auth/logout-everywhere' && i?.method === 'POST')).toBe(true);
  });

  it('signed in by a reverse proxy with a sign-out address: goes there', async () => {
    const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => {});
    try {
      mockFetch({
        'GET /api/auth/status': status(kid),
        'GET /api/alerts/count': { unread: 0 },
        'GET /api/account/alerts': prefs,
        'GET /api/auth/sign-ins': { sign_ins: [rows[1]], proxy: true },
        'POST /api/auth/logout-everywhere': { ok: true, sign_out_url: 'https://auth.example.com/logout' },
      });
      renderAt('/account');
      const user = userEvent.setup();
      expect(await screen.findByText("This browser is signed in through your proxy, so it isn't on the list.")).toBeInTheDocument();
      await user.click(await screen.findByRole('button', { name: 'Sign out everywhere' }));
      const sure = await screen.findByRole('alertdialog', { name: 'Sign out everywhere?' });
      await user.click(within(sure).getByRole('button', { name: 'Sign out everywhere' }));
      await waitFor(() => expect(assign).toHaveBeenCalledWith('https://auth.example.com/logout'));
    } finally {
      assign.mockRestore();
    }
  });

  it('says older alerts may not stop only while some belong to no sign-in', async () => {
    for (const older of [true, false]) {
      mockFetch({
        'GET /api/auth/status': status(kid),
        'GET /api/alerts/count': { unread: 0 },
        'GET /api/account/alerts': prefs,
        'GET /api/auth/sign-ins': { sign_ins: rows, older_alerts: older },
      });
      renderAt('/account');
      await screen.findByRole('list', { name: "Where you're signed in" });
      const note = screen.queryByText('Older alerts may not stop when you sign one out.');
      if (older) expect(note).toBeInTheDocument();
      else expect(note).not.toBeInTheDocument();
      cleanup();
    }
  });

  it('says so when a sign-in had already ended, and shows the list again', async () => {
    let asked = 0;
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs,
      'GET /api/auth/sign-ins': () => {
        asked += 1;
        return reply(200, { sign_ins: asked === 1 ? rows : [rows[0]] });
      },
      'DELETE /api/auth/sign-ins/8': () => reply(404, { detail: 'That sign-in has already ended.' }),
    });
    renderAt('/account');
    const user = userEvent.setup();
    const list = await screen.findByRole('list', { name: "Where you're signed in" });
    await user.click(within(list).getByRole('button', { name: 'Sign out: The phone or TV app' }));
    expect(await screen.findByText('That sign-in has already ended.')).toHaveAttribute('role', 'alert');
    await waitFor(() => expect(within(list).queryByText('The phone or TV app')).not.toBeInTheDocument());
  });
});

describe('Sign in through your proxy', () => {
  const PROXY = {
    on: false, header: 'Remote-User', email_header: null, new_profiles: false, sign_out_url: null,
    trusted_proxies: '172.18.0.5',
    seen: { through_proxy: true, wildcard: false, name: 'boss', email: null },
  };
  const MEDIA_OFF = {
    plex: { account: null, machine_id: null, server_name: null, signin: false, new_profiles: true, ready: false, connected: false, linked: 0 },
    jellyfin: { url: null, server_id: null, server_name: null, signin: false, new_profiles: true, ready: false, api_key_set: false, linked: 0 },
    emby: { url: null, server_id: null, server_name: null, signin: false, new_profiles: true, ready: false, api_key_set: false, linked: 0 },
  };

  it('shows what came through and turns it on', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': MEDIA_OFF,
      'GET /api/settings/proxy-sign-in': PROXY,
      'PUT /api/settings/proxy-sign-in': (init) => reply(200, { ...PROXY, ...JSON.parse(init.body) }),
    });
    renderAt('/settings/sign-in');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Sign in through your proxy' });
    expect(await within(card).findByLabelText('What this page brought')).toHaveTextContent(
      'This page came through a trusted proxy, and the header says boss.',
    );
    // The optional headers wait under Show advanced.
    expect(within(card).queryByLabelText(/Sign-out address/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Show advanced' }));
    await user.type(within(card).getByLabelText(/Sign-out address/), 'https://auth.example.com/logout');
    await user.click(within(card).getByRole('checkbox', { name: 'Sign people in from the header' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByRole('button', { name: 'No changes' })).toBeDisabled();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/proxy-sign-in')).toEqual({
      on: true, header: 'Remote-User', email_header: null, new_profiles: false,
      sign_out_url: 'https://auth.example.com/logout',
    });
    // A saved one shows without Show advanced, and doesn't vanish while it's emptied.
    await user.click(screen.getByRole('button', { name: 'Hide advanced' }));
    const out = within(card).getByLabelText(/Sign-out address/);
    expect(out).toHaveValue('https://auth.example.com/logout');
    await user.clear(out);
    expect(within(card).getByLabelText(/Sign-out address/)).toHaveValue('');
  });

  it('says when the page did not come through a trusted proxy', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': MEDIA_OFF,
      'GET /api/settings/proxy-sign-in': { ...PROXY, seen: { through_proxy: false, wildcard: false, name: null, email: null } },
    });
    renderAt('/settings/sign-in');
    expect(await screen.findByText(/didn’t come through a trusted proxy\. Trusted now: 172\.18\.0\.5/)).toBeInTheDocument();
  });

  it('tells someone the proxy signed in why they have no profile', async () => {
    mockFetch({
      'GET /api/auth/status': {
        setup_needed: false, user: null, media_sign_in: [],
        proxy_problem: 'Your sign-in name mom has no Requestarr account yet. Ask an admin, or sign in with a password.',
      },
    });
    renderAt('/');
    expect(await screen.findByRole('alert')).toHaveTextContent('Your sign-in name mom has no Requestarr account yet.');
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  });
});

describe('Signing in with Plex, Jellyfin and Emby', () => {
  const limits = { movie: null, tv: null, book: null, game: null, comic: null };
  const out = (extra = {}) => ({ setup_needed: false, user: null, media_sign_in: [], ...extra });
  const BOTH = [{ kind: 'plex', name: 'Plex' }, { kind: 'jellyfin', name: 'Jellyfin' }];

  beforeEach(async () => {
    sessionStorage.clear();
    const { nav } = await import('./plexSignIn.js');
    nav.go = vi.fn();
  });

  it('signs in with a Jellyfin account', async () => {
    let signedIn = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': () => reply(200, signedIn ? status(kid) : out({ media_sign_in: BOTH })),
      'POST /api/auth/media/jellyfin': () => {
        signedIn = true;
        return reply(200, { user: kid });
      },
    });
    renderAt('/');
    const user = userEvent.setup();
    expect(await screen.findByRole('button', { name: 'Sign in with Plex' })).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Jellyfin' }));
    expect(screen.getByText(/passes them to Jellyfin and doesn’t keep them/)).toBeInTheDocument();
    await user.type(screen.getByLabelText('Jellyfin user name'), 'ann');
    await user.type(screen.getByLabelText('Jellyfin password'), 'ann pw');
    await user.click(screen.getByRole('button', { name: 'Sign in with Jellyfin' }));
    await vi.waitFor(() =>
      expect(bodyOf(fetchMock, 'POST', '/api/auth/media/jellyfin')).toEqual({ username: 'ann', password: 'ann pw' }),
    );
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Sign in with Plex' })).not.toBeInTheDocument());
  });

  it('shows only the Requestarr form when no media server is on', async () => {
    mockFetch({ 'GET /api/auth/status': out() });
    renderAt('/');
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sign in with Plex' })).not.toBeInTheDocument();
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
  });

  it('goes to plex.tv and finishes the sign-in when it comes back', async () => {
    const { nav } = await import('./plexSignIn.js');
    const fetchMock = mockFetch({
      'GET /api/auth/status': out({ media_sign_in: BOTH }),
      'POST /api/auth/plex/start': {
        handle: 'h-1', code: 'longcode', url: 'https://app.plex.tv/auth#?clientID=c&code=longcode',
      },
    });
    renderAt('/');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Sign in with Plex' }));
    await vi.waitFor(() => expect(nav.go).toHaveBeenCalled());
    expect(bodyOf(fetchMock, 'POST', '/api/auth/plex/start')).toEqual({ purpose: 'signin' });
    const url = nav.go.mock.calls[0][0];
    expect(url.startsWith('https://app.plex.tv/auth#?clientID=c&code=longcode&forwardUrl=')).toBe(true);
    expect(JSON.parse(sessionStorage.getItem('requestarr-plex'))).toMatchObject({ handle: 'h-1', purpose: 'signin' });
    cleanup();

    // plex.tv sends the page back.
    let signedIn = false;
    const approved = later({ user: kid });
    const back = mockFetch({
      'GET /api/auth/status': () => reply(200, signedIn ? status(kid) : out({ media_sign_in: BOTH })),
      'POST /api/auth/plex/check': approved.answer,
    });
    renderAt('/');
    expect(await screen.findByText('Finishing your Plex sign-in…')).toBeInTheDocument();
    await vi.waitFor(() => expect(bodyOf(back, 'POST', '/api/auth/plex/check')).toEqual({ handle: 'h-1' }));
    signedIn = true;
    await approved.give();
    await waitFor(() => expect(screen.queryByText('Finishing your Plex sign-in…')).not.toBeInTheDocument());
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Sign in with Plex' })).not.toBeInTheDocument());
    expect(sessionStorage.getItem('requestarr-plex')).toBeNull();
  });

  it('says why a Plex sign-in was turned away', async () => {
    sessionStorage.setItem('requestarr-plex', JSON.stringify({ handle: 'h-2', purpose: 'signin', at: Date.now() }));
    mockFetch({
      'GET /api/auth/status': out({ media_sign_in: BOTH }),
      'POST /api/auth/plex/check': () =>
        reply(403, { detail: "Your Plex account can't use this Plex server. Ask its owner to share it with you." }),
    });
    renderAt('/');
    expect(await screen.findByRole('alert')).toHaveTextContent('Ask its owner to share it with you.');
    expect(screen.getByRole('button', { name: 'Sign in with Plex' })).toBeInTheDocument();
  });

  it('links and unlinks accounts on My account, and a first password needs no current one', async () => {
    const ann = { ...kid, has_password: false, limits };
    let links = [{ kind: 'plex', service: 'Plex', name: 'AnnPlex' }];
    const available = [{ kind: 'plex', name: 'Plex' }, { kind: 'jellyfin', name: 'Jellyfin' }];
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(ann),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/media': () => reply(200, { links, available }),
      'POST /api/account/media/jellyfin': () => {
        links = [...links, { kind: 'jellyfin', service: 'Jellyfin', name: 'Ann' }];
        return reply(200, { links, available });
      },
      'DELETE /api/account/media/plex': () => {
        links = links.filter((l) => l.kind !== 'plex');
        return reply(200, { links, available });
      },
      'POST /api/auth/password': { user: { ...ann, has_password: true } },
    });
    renderAt('/account');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Sign-in accounts' });
    expect(await within(card).findByText('AnnPlex')).toBeInTheDocument();
    expect(within(card).getByText(/You have no Requestarr password/)).toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: 'Link Plex' })).not.toBeInTheDocument();
    await user.click(within(card).getByRole('button', { name: 'Link Jellyfin' }));
    await user.type(within(card).getByLabelText('Jellyfin user name'), 'ann');
    await user.type(within(card).getByLabelText('Jellyfin password'), 'ann pw');
    await user.click(within(card).getByRole('button', { name: 'Link' }));
    expect(await within(card).findByText('Your Jellyfin account is linked.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/account/media/jellyfin')).toEqual({ username: 'ann', password: 'ann pw' });
    await user.click(within(card).getByRole('button', { name: 'Unlink Plex' }));
    expect(await within(card).findByText('Your Plex account is unlinked.')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Link Plex' })).toBeInTheDocument();

    expect(screen.getByRole('heading', { name: 'Choose a Requestarr password' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Current password')).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('New password'), 'ann own pass 1');
    await user.type(screen.getByLabelText('New password again'), 'ann own pass 1');
    await user.click(screen.getByRole('button', { name: 'Choose password' }));
    await vi.waitFor(() =>
      expect(bodyOf(fetchMock, 'POST', '/api/auth/password')).toEqual({ current_password: '', new_password: 'ann own pass 1' }),
    );
  });

  it('hides sign-in accounts when no media server is set up', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, has_password: true, limits }),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/media': { links: [], available: [] },
    });
    renderAt('/account');
    expect(await screen.findByRole('heading', { name: 'Change my password' })).toBeInTheDocument();
    await act(async () => {});
    expect(screen.queryByRole('region', { name: 'Sign-in accounts' })).not.toBeInTheDocument();
  });

  const MEDIA = {
    plex: { account: null, machine_id: null, server_name: null, signin: false, new_profiles: true, ready: false, connected: false, linked: 0 },
    jellyfin: { url: null, server_id: null, server_name: null, signin: false, new_profiles: true, ready: false, api_key_set: false, linked: 0 },
    emby: { url: null, server_id: null, server_name: null, signin: false, new_profiles: true, ready: false, api_key_set: false, linked: 0 },
  };

  it('connects Plex from Settings', async () => {
    const { nav } = await import('./plexSignIn.js');
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': MEDIA,
      'POST /api/auth/plex/start': { handle: 'h-3', code: 'c', url: 'https://app.plex.tv/auth#?clientID=c&code=c' },
    });
    renderAt('/settings/sign-in');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Connect Plex' }));
    await vi.waitFor(() => expect(nav.go).toHaveBeenCalled());
    expect(bodyOf(fetchMock, 'POST', '/api/auth/plex/start')).toEqual({ purpose: 'connect' });
  });

  it('picks the Plex server and imports its people', async () => {
    const connected = { ...MEDIA, plex: { ...MEDIA.plex, account: 'BossPlex', connected: true, linked: 1 } };
    let saved = connected;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': () => reply(200, saved),
      'GET /api/settings/media/plex/servers': { servers: [{ id: 'srv', name: 'Home', owned: true }] },
      'POST /api/settings/media/plex/test': { server_name: 'Home', url: null },
      'PUT /api/settings/media/plex': () => {
        saved = { ...connected, plex: { ...connected.plex, machine_id: 'srv', server_name: 'Home', signin: true, ready: true } };
        return reply(200, saved);
      },
      'GET /api/settings/media/plex/accounts': {
        accounts: [
          { ref: '11', name: 'BossPlex', owner: true, linked_to: { id: 1, username: 'Boss' }, match: null },
          { ref: '22', name: 'Friend', owner: false, linked_to: null, match: { id: 5, username: 'friend' } },
          { ref: '33', name: 'Cousin Ray', owner: false, linked_to: null, match: null },
        ],
      },
      'GET /api/users': [
        { ...boss, media: [{ kind: 'plex', service: 'Plex', name: 'BossPlex' }] },
        { ...kid, id: 5, username: 'friend', media: [] },
      ],
      'POST /api/settings/media/plex/import': { made: 1, linked: 1, skipped: 0 },
    });
    renderAt('/settings/sign-in');
    const user = userEvent.setup();
    const plex = await screen.findByRole('region', { name: 'Plex' });
    expect(within(plex).getByText(/Connected as BossPlex/)).toBeInTheDocument();
    await user.click(within(plex).getByRole('button', { name: 'Pick the Plex server' }));
    const pick = screen.getByRole('dialog', { name: 'Pick the Plex server' });
    expect(await within(pick).findByRole('option', { name: 'Home' })).toBeInTheDocument();
    // Test checks the server picked (and an address, if one is typed).
    await user.click(within(pick).getByRole('button', { name: 'Test' }));
    expect(await within(pick).findByText('Found Home. Its address is found through plex.tv.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/media/plex/test')).toEqual({ machine_id: 'srv', url: '' });
    await user.click(within(pick).getByRole('button', { name: 'Save' }));
    await vi.waitFor(() =>
      expect(bodyOf(fetchMock, 'PUT', '/api/settings/media/plex')).toEqual({ machine_id: 'srv', signin: true, new_profiles: true, url: '' }),
    );
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(within(plex).getByText('Home')).toBeInTheDocument();
    expect(within(plex).getByText('Found through plex.tv')).toBeInTheDocument();
    await user.click(await within(plex).findByRole('button', { name: 'Import people' }));
    const people = await within(plex).findByRole('list', { name: 'Plex people' });
    expect(within(people).getByText('Linked to Boss')).toBeInTheDocument();
    expect(within(people).getByLabelText('User for Friend')).toHaveValue('5');
    expect(within(people).getByLabelText('User for Cousin Ray')).toHaveValue('');
    expect(within(people).getByLabelText('Import BossPlex')).toBeDisabled();
    await user.click(within(plex).getByRole('button', { name: 'Import 2' }));
    expect(await within(plex).findByText('Made 1 new user, linked 1.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/media/plex/import')).toEqual({
      accounts: [{ ref: '22', profile_id: 5 }, { ref: '33', profile_id: null }],
    });
  });

  it('keeps Plex people in step', async () => {
    const ready = {
      ...MEDIA,
      plex: {
        ...MEDIA.plex, account: 'BossPlex', connected: true, linked: 2, machine_id: 'srv', server_name: 'Home', signin: true, ready: true,
        sync: {
          new: false, role_id: null, off: false, emails: false, skip: [],
          last: { at: '2026-12-29T08:00:00+00:00', made: 0, turned_off: 0, back_on: 0, emails: 0, lost: 0, look_alike: ['Friend'], error: null },
        },
      },
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': ready,
      'GET /api/settings/media/plex/servers': { servers: [{ id: 'srv', name: 'Home', owned: true }] },
      'GET /api/roles': ROLES_REPLY,
      'GET /api/settings/media/plex/accounts': {
        accounts: [
          { ref: '11', name: 'BossPlex', owner: true, linked_to: { id: 1, username: 'Boss' }, match: null },
          { ref: '22', name: 'Friend', owner: false, linked_to: null, match: { id: 5, username: 'friend' } },
          { ref: '33', name: 'Cousin Ray', owner: false, linked_to: null, match: null },
        ],
      },
      'PUT /api/settings/media/plex/sync': () => reply(200, ready),
      'POST /api/settings/media/plex/sync/run': () => reply(200, {
        ...ready, result: { made: 1, turned_off: 1, back_on: 0, emails: 2, lost: 1, look_alike: [], error: null },
      }),
    });
    renderAt('/settings/sign-in');
    const user = userEvent.setup();
    const plex = await screen.findByRole('region', { name: 'Plex' });
    await user.click(await within(plex).findByRole('button', { name: 'Keep people in step' }));
    const panel = await within(plex).findByRole('region', { name: 'Keep Plex people in step' });
    expect(within(panel).getByText('These look like users you already have, so none was made: Friend. Link them with Import people.')).toBeInTheDocument();
    await user.click(within(panel).getByLabelText('Make users for people new on Plex'));
    await user.selectOptions(within(panel).getByRole('combobox', { name: /Role for new users/ }), await within(panel).findByRole('option', { name: 'Kids' }));
    await user.click(within(panel).getByLabelText('Turn off the users who lose access to Plex. They come back on if access returns.'));
    await user.click(within(panel).getByLabelText('Copy email addresses from Plex, for alert emails. An email someone typed themselves stays.'));
    expect(within(panel).queryByLabelText('Leave out BossPlex')).not.toBeInTheDocument();
    await user.click(await within(panel).findByLabelText('Leave out Cousin Ray'));
    await user.click(within(panel).getByRole('button', { name: 'Save and run now' }));
    expect(await within(panel).findByRole('status')).toHaveTextContent('1 new user, 1 turned off, 0 back on, 2 emails updated.');
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/media/plex/sync')).toEqual({
      new: true, role_id: 3, off: true, emails: true, skip: [{ ref: '33', name: 'Cousin Ray' }],
    });
  });

  it('shows whose Plex plays are read, and turns watch history off', async () => {
    const card = {
      on: true, plex: true, read_at: Date.now() / 1000 - 120, plays: 3, playing: 0,
      unmatched: ['Stranger'], owner: { account: 'BossPlex', profile: 'Boss' },
      profiles: [{ id: 2, name: 'kid', watched: 2 }, { id: 1, name: 'Boss', watched: 1 }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': MEDIA,
      'GET /api/settings/watching': card,
      'PUT /api/settings/watching': { ...card, on: false, profiles: [], unmatched: [] },
    });
    renderAt('/settings/sign-in');
    const box = await screen.findByRole('region', { name: 'Watch history' });
    expect(await within(box).findByText('2 minutes ago', { exact: false })).toBeInTheDocument();
    expect(within(box).getByText('Boss', { selector: 'strong' })).toBeInTheDocument();
    const list = within(box).getByRole('list', { name: 'Watched, by user' });
    expect(within(list).getByText('2 movies and episodes')).toBeInTheDocument();
    expect(within(list).getByText('1 movie or episode')).toBeInTheDocument();
    expect(within(box).getByText(/Not linked to a user, so not read: Stranger/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(box).getByRole('checkbox', { name: /Read what people watch on Plex/ }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/watching')).toEqual({ on: false }));
    await vi.waitFor(() => expect(within(box).queryByRole('list')).not.toBeInTheDocument());
  });

  it('tests and saves Jellyfin without sending the saved key back', async () => {
    const ready = {
      ...MEDIA,
      jellyfin: { ...MEDIA.jellyfin, url: 'http://jelly.test:8096', server_id: 'j', server_name: 'Jelly', signin: true, ready: true, api_key_set: true },
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': ready,
      'POST /api/settings/media/jellyfin/test': { server_name: 'Jelly', version: '10.10.7', users: 3 },
      'PUT /api/settings/media/jellyfin': { ...ready, links_removed: 0 },
    });
    renderAt('/settings/sign-in');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Jellyfin' });
    expect(within(card).getByText('http://jelly.test:8096')).toBeInTheDocument();
    expect(within(card).getByText('Same as above')).toBeInTheDocument();
    await user.click(within(card).getByRole('button', { name: 'Edit Jellyfin' }));
    const editing = screen.getByRole('dialog', { name: 'Edit Jellyfin' });
    expect(within(editing).getByLabelText('Address')).toHaveValue('http://jelly.test:8096');
    expect(within(editing).getByLabelText('Address')).toHaveFocus();
    expect(within(editing).getByLabelText('API key')).toHaveAttribute('placeholder', 'Saved. Paste a new one to change it.');
    await user.click(within(editing).getByRole('button', { name: 'Test' }));
    expect(await within(editing).findByText('Found Jelly (Jellyfin 10.10.7) with 3 people.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/media/jellyfin/test')).toMatchObject({ url: 'http://jelly.test:8096', api_key: null });
    await user.click(within(editing).getByLabelText('Make a user for anyone with a Jellyfin account the first time they sign in'));
    await user.type(within(editing).getByLabelText('Address people open (optional)'), 'https://watch.example.org');
    await user.click(within(editing).getByRole('button', { name: 'Save' }));
    await vi.waitFor(() =>
      expect(bodyOf(fetchMock, 'PUT', '/api/settings/media/jellyfin')).toEqual({
        url: 'http://jelly.test:8096', api_key: null, signin: true, new_profiles: false, play_url: 'https://watch.example.org',
      }),
    );
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('says what each media library holds, or what went wrong', async () => {
    const read = Date.UTC(2026, 11, 27, 18, 5) / 1000;
    const ready = {
      ...MEDIA,
      plex: { ...MEDIA.plex, account: 'BossPlex', connected: true, machine_id: 'srv', ready: true, found_url: 'http://10.0.0.5:32400', library: { movies: 1204, shows: 1, albums: 38, read_at: read, error: null } },
      jellyfin: { ...MEDIA.jellyfin, url: 'http://jelly.test:8096', server_id: 'j', ready: true, api_key_set: true, library: { movies: null, shows: null, read_at: null, error: "Jellyfin didn't accept the saved API key." } },
    };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': ready,
      'GET /api/settings/media/plex/servers': { servers: [{ id: 'srv', name: 'Home', owned: true }] },
    });
    renderAt('/settings/sign-in');
    const plex = await screen.findByRole('region', { name: 'Plex' });
    expect(within(plex).getByText(/Library: 1,204 movies, 1 show and 38 albums, read/)).toBeInTheDocument();
    expect(within(plex).getByText('Found through plex.tv (http://10.0.0.5:32400)')).toBeInTheDocument();
    await userEvent.setup().click(within(plex).getByRole('button', { name: 'Edit Plex' }));
    expect(within(screen.getByRole('dialog', { name: 'Edit Plex' })).getByText(/found http:\/\/10\.0\.0\.5:32400/)).toBeInTheDocument();
    const jelly = screen.getByRole('region', { name: 'Jellyfin' });
    expect(within(jelly).getByText(/Couldn’t read the Jellyfin library: Jellyfin didn't accept/)).toBeInTheDocument();
  });

  it('shows linked accounts on Profiles, and they need no first password', async () => {
    const ray = {
      id: 7, username: 'Cousin Ray', display_name: null, role: 'user', is_admin: false, can_manage: false,
      is_active: true, must_change_password: false, has_password: false, auto_approve: false,
      auto_approve_kinds: [], limits, media: [{ kind: 'plex', service: 'Plex', name: 'Cousin Ray' }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': [{ ...boss, role: 'admin', is_active: true, has_password: true, limits, media: [] }, ray],
      'GET /api/roles': ROLES_REPLY,
      'DELETE /api/users/7/media/plex': { ...ray, media: [] },
    });
    renderAt('/users');
    const row = await screen.findByRole('listitem', { name: 'Cousin Ray' });
    expect(within(row).getByText(/Signs in with Plex as Cousin Ray/)).toBeInTheDocument();
    expect(within(row).queryByText(/needs a first password/)).not.toBeInTheDocument();
    expect(screen.queryByText(/need a first password/)).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(row).getByRole('button', { name: "Unlink Cousin Ray's Plex account" }));
    await user.click(within(screen.getByRole('alertdialog', { name: "Unlink Cousin Ray's Plex account?" })).getByRole('button', { name: 'Unlink' }));
    await vi.waitFor(() =>
      expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/users/7/media/plex' && i.method === 'DELETE')).toBe(true),
    );
  });
});

describe('Only what is set up', () => {
  const dune = { kind: 'movie', title: 'Dune', year: 2021, tmdb_id: 438631, poster: null, overview: 'Spice.', state: 'none' };

  it('searches only kinds whose app is connected, and offers only those filters', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie', 'book', 'comic'] },
      'GET /api/searches': [],
      'GET /api/search?kind=movie&q=dune&keep=false': [dune],
      'GET /api/search?kind=book&q=dune&keep=false': [],
      'GET /api/search?kind=comic&q=dune&keep=false': [],
      'GET /api/search?kind=person&q=dune&keep=false': [],
      'POST /api/searches': () => reply(204),
    });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Movies', 'Books', 'Comics', 'People']);
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Search movies, books, comics and people');
    await userEvent.setup().type(screen.getByLabelText('Search'), 'dune');
    expect(await screen.findByText('Dune')).toBeInTheDocument();
    const asked = fetchMock.mock.calls.map(([u]) => u).filter((u) => u.startsWith('/api/search?'));
    expect(asked.some((u) => u.includes('kind=tv') || u.includes('kind=game'))).toBe(false);
  });

  it('leaves out People when neither movies nor TV are set up', async () => {
    mockFetch({ 'GET /api/auth/status': { ...status(kid), kinds: ['game'] }, 'GET /api/searches': [] });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Games']);
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Find a game');
  });

  it('says when nothing is set up yet, on Search and Discover', async () => {
    mockFetch({ 'GET /api/auth/status': { ...status(boss), kinds: [] }, 'GET /api/searches': [] });
    renderAt('/search');
    expect(await screen.findByText(/Nothing can be searched for or asked for yet. Connect Radarr/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Search')).not.toBeInTheDocument();
    cleanup();
    mockFetch({ 'GET /api/auth/status': { ...status(kid), kinds: [] } });
    renderAt('/');
    expect(await screen.findByText(/An admin connects the server's apps first/)).toBeInTheDocument();
  });

  it('shows only the Discover tabs whose app is connected', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['tv', 'game'] },
      'GET /api/discover?kind=tv&row=trending': { ready: true, rows: [] },
      'GET /api/discover?kind=tv&row=popular': { ready: true, rows: [] },
    });
    renderAt('/');
    const tabs = await screen.findByRole('tablist', { name: 'What to discover' });
    expect(within(tabs).getAllByRole('tab').map((t) => t.textContent)).toEqual(['TV']);
    expect(within(tabs).getByRole('tab', { name: 'TV' })).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u.startsWith('/api/discover?kind=tv'))).toBe(true));
    expect(fetchMock.mock.calls.some(([u]) => u.includes('kind=movie'))).toBe(false);
  });

  it('shows the new kind as soon as an admin connects its app', async () => {
    let kinds = [];
    mockFetch({
      'GET /api/auth/status': () => reply(200, { ...status(boss), kinds }),
      'GET /api/settings/services': { arcadarr: { url: null, api_key_set: false, ready: false } },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'PUT /api/settings/services/arcadarr': () => {
        kinds = ['game'];
        return reply(200, { url: 'http://arcadarr:8686', api_key_set: true, ready: true });
      },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Set up Arcadarr' }));
    const setUp = screen.getByRole('dialog', { name: 'Set up Arcadarr' });
    await user.type(within(setUp).getByLabelText('Arcadarr address'), 'http://arcadarr:8686');
    await user.type(within(setUp).getByLabelText('Arcadarr API key'), 'k'.repeat(32));
    await user.click(within(setUp).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(kinds).toEqual(['game']));
    await user.click(screen.getAllByRole('link', { name: 'Search' })[0]);
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Games']);
  });
});

describe('Search as you type', () => {
  const dune = { kind: 'movie', title: 'Dune', year: 2021, tmdb_id: 438631, poster: null, overview: 'Spice.', state: 'none' };
  const prophecy = {
    kind: 'tv', title: 'Dune: Prophecy', year: 2024, tvdb_id: 9, poster: null, state: 'none', seasons: [{ number: 1, state: 'none' }],
  };
  const live = (kind, q = 'dune') => `GET /api/search?kind=${kind}&q=${q}&keep=false`;
  const searched = (fetchMock) => fetchMock.mock.calls.filter(([u]) => u.startsWith('/api/search?')).length;
  const LONG = { timeout: 3000 };

  it('shows every kind in labelled rows as you type, and filters them without searching again', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [live('movie')]: [dune],
      [live('tv')]: [prophecy],
      [live('book')]: [],
      [live('game')]: () => reply(503, { detail: "Games can't be requested yet: an admin connects Arcadarr on the Settings page." }),
      [live('comic')]: () => reply(502, { detail: "Bindarr isn't answering." }),
      [live('music')]: [],
      [live('manga')]: [],
      [live('magazine')]: [],
      [live('podcast')]: [],
      [live('person')]: [],
      'POST /api/searches': () => reply(204),
    });
    renderAt('/search');
    const user = userEvent.setup();
    expect(await screen.findByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Search')).toHaveAttribute(
      'placeholder', 'Search movies, TV, books, games, comics, music, manga, magazines, podcasts and people',
    );
    await user.type(screen.getByLabelText('Search'), 'dune');
    // At once: a row of grey cards for each kind, before typing has even paused.
    expect(screen.getAllByTestId('searching')).toHaveLength(10);
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeInTheDocument();
    // No Search press: the rows fill in on their own.
    const movies = await screen.findByRole('region', { name: 'Movies' }, LONG);
    expect(await within(movies).findByText('Dune', {}, LONG)).toBeInTheDocument();
    expect(within(movies).getByRole('heading', { name: /Movies/ })).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'TV' })).getByText('Dune: Prophecy')).toBeInTheDocument();
    await screen.findByText('2 results', {}, LONG);
    // A source that failed says so in its own row; empty and unset ones don't show.
    expect(within(screen.getByRole('region', { name: 'Comics' })).getByText("Couldn't search comics right now: Bindarr isn't answering.")).toBeInTheDocument();
    for (const name of ['Books', 'Games', 'Music', 'Manga', 'Magazines', 'Podcasts', 'People']) {
      expect(screen.queryByRole('region', { name })).toBeNull();
    }
    expect(searched(fetchMock)).toBe(10);
    // Settled words go into recent searches as one "All" search.
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/searches')).toEqual({ kind: 'all', q: 'dune', platform: null, found: 2 }), LONG);

    // A filter after the search narrows what's there, without searching again.
    await user.click(screen.getByRole('button', { name: 'Movies' }));
    expect(screen.getByRole('button', { name: 'Movies' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Movies' })).toHaveTextContent(/^Movies$/);
    expect(screen.getByRole('button', { name: 'Movies' }).querySelector('svg')).not.toBeNull(); // the tick
    expect(screen.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText('Dune')).toBeInTheDocument();
    expect(screen.queryByText('Dune: Prophecy')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'TV' }));
    expect(screen.getByText('Dune: Prophecy')).toBeInTheDocument();
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Search movies and TV');
    // All again: every row is back.
    await user.click(screen.getByRole('button', { name: 'All' }));
    expect(screen.getByRole('button', { name: 'Movies' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText("Couldn't search comics right now: Bindarr isn't answering.")).toBeInTheDocument();
    expect(searched(fetchMock)).toBe(10);
  });

  it('only shows the newest words, and asks for a filter picked before typing', async () => {
    const old = later([{ ...dune, title: 'Dun Answer' }]);
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [live('book', 'du')]: old.answer,
      [live('book')]: [],
      'GET /api/search/series?q=du': { results: [], limit: 50 },
      'GET /api/search/series?q=dune': { results: [], limit: 50 },
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Books' }));
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Find a book or author');
    await user.type(screen.getByLabelText('Search'), 'du');
    await vi.waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/api/search?kind=book&q=du&keep=false')).toBe(true), LONG);
    const first = fetchMock.mock.calls.find(([u]) => u === '/api/search?kind=book&q=du&keep=false')[1];
    await user.type(screen.getByLabelText('Search'), 'ne');
    expect(await screen.findByText('Nothing found for “dune”', {}, LONG)).toBeInTheDocument();
    // The "du" search was stopped, and its late answer never shows.
    expect(first.signal.aborted).toBe(true);
    await old.give();
    expect(screen.queryByText('Dun Answer')).toBeNull();
    // Only books were searched.
    expect(fetchMock.mock.calls.filter(([u]) => u.startsWith('/api/search?')).map(([u]) => u)).toEqual([
      '/api/search?kind=book&q=du&keep=false', '/api/search?kind=book&q=dune&keep=false',
    ]);
  });
});

describe('Status badges', () => {
  beforeEach(() => window.localStorage.removeItem('requestarr.myRequests'));

  it('shows where each request is on My requests and follows it while the page is open', async () => {
    const downloading = {
      ...pendingReq, id: 7, status: 'downloading',
      badge: { stage: 'downloading', percent: 62, left: 1080, episode: null, release: null, note: null },
    };
    const declined = { ...pendingReq, id: 8, title: 'Alien', year: 1979, status: 'declined', decline_reason: 'Not this one', badge: { stage: 'declined' } };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([downloading, declined]),
      'GET /api/live?ids=7&since=-1&wait=0': { version: 3, requests: { 7: { status: 'downloading', badge: downloading.badge } } },
      'GET /api/live?ids=7&since=3&wait=25': () => reply(200, { version: 4, requests: { 7: { status: 'available', badge: { stage: 'available' } } } }),
      'GET /api/live?ids=7&since=4&wait=25': () => new Promise(() => {}),
    });
    renderAt('/requests');
    const row = (name) => within(screen.getByText(name).closest('li'));
    expect(await screen.findByText('The Matrix (1999)')).toBeInTheDocument();
    expect(row('Alien (1979)').getByText('Declined')).toBeInTheDocument();
    expect(row('Alien (1979)').getByText(/Not this one/)).toBeInTheDocument();
    // Only the one that can still move is followed.
    await waitFor(() => expect(row('The Matrix (1999)').getByText('Available')).toBeInTheDocument());
    expect(fetchMock.mock.calls.filter(([u]) => u.startsWith('/api/live')).map(([u]) => u)).toEqual([
      '/api/live?ids=7&since=-1&wait=0', '/api/live?ids=7&since=3&wait=25', '/api/live?ids=7&since=4&wait=25',
    ]);
    expect(row('The Matrix (1999)').queryByRole('progressbar')).toBeNull();
  });

  it('draws a download with its bar, percent and time left', async () => {
    const downloading = { ...pendingReq, id: 7, status: 'downloading', badge: { stage: 'downloading', percent: 62, left: 1080 } };
    mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([downloading]),
      'GET /api/live?ids=7&since=-1&wait=0': () => new Promise(() => {}),
    });
    renderAt('/requests');
    const bar = await screen.findByRole('progressbar', { name: 'Download progress' });
    expect(bar).toHaveAttribute('aria-valuenow', '62');
    expect(screen.getByText('62%')).toBeInTheDocument();
    expect(screen.getByText('18 min left')).toBeInTheDocument();
    expect(screen.getByText('Downloading')).toBeInTheDocument();
  });

  it('puts the badge on search cards and a report link on one that needs attention', async () => {
    const asked = { ...matrix, state: 'requested', request_ids: [7], badge: { stage: 'searching' } };
    const stuck = { ...pendingReq, id: 9, status: 'failed', error: "Radarr didn't answer.", badge: { stage: 'attention' } };
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=matrix': [asked],
      'GET /api/live?ids=7&since=-1&wait=0': () => new Promise(() => {}),
      [MINE]: minePage([stuck]),
      'GET /api/live?ids=9&since=-1&wait=0': () => new Promise(() => {}),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Movies' }));
    await user.type(screen.getByLabelText('Search'), 'matrix');
    await searchNow(user);
    expect(await screen.findByText('Searching')).toBeInTheDocument();
    // The grey box no longer repeats it.
    expect(screen.getByText('Requested')).toBeInTheDocument();
    cleanup();
    renderAt('/requests');
    expect(await screen.findByText('Needs attention')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Report a problem' })).toBeInTheDocument();
  });

  it('links what is there to where it plays, and adds the link when it arrives', async () => {
    const plex = { on: 'plex', name: 'Plex', verb: 'play', url: 'https://app.plex.tv/desktop/#!/server/s/details?key=%2Flibrary%2Fmetadata%2F101' };
    const there = { ...pendingReq, id: 7, status: 'available', badge: { stage: 'available' }, play: plex };
    const coming = { ...pendingReq, id: 8, title: 'Alien', year: 1979, status: 'downloading', badge: { stage: 'downloading', percent: 99, left: 5 }, play: null };
    const book = {
      ...pendingReq, id: 9, kind: 'book', title: 'Hyperion', year: 1989, status: 'available', badge: { stage: 'available' },
      play: { on: 'bookend', name: 'Bookend', verb: 'listen', url: 'https://books.example.org/search?q=Hyperion' },
    };
    const sneaky = { ...pendingReq, id: 10, title: 'Bad link', year: 2000, status: 'available', badge: { stage: 'available' }, play: { ...plex, url: 'javascript:alert(1)' } };
    mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([there, coming, book, sneaky]),
      'GET /api/live?ids=8&since=-1&wait=0': { version: 1, requests: { 8: { status: 'available', badge: { stage: 'available' }, play: { ...plex, url: 'https://app.plex.tv/alien' } } } },
      'GET /api/live?ids=8&since=1&wait=25': () => new Promise(() => {}),
    });
    renderAt('/requests');
    const link = await screen.findByRole('link', { name: 'Play on Plex: The Matrix' });
    expect(link).toHaveAttribute('href', plex.url);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByRole('link', { name: 'Listen in Bookend: Hyperion' })).toHaveAttribute('href', 'https://books.example.org/search?q=Hyperion');
    expect(await screen.findByRole('link', { name: 'Play on Plex: Alien' })).toHaveAttribute('href', 'https://app.plex.tv/alien');
    expect(screen.queryByRole('link', { name: /Bad link/ })).toBeNull();
  });
});

describe('Links settings', () => {
  it('saves where Bookend and Arcadarr open', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/links': { arcadarr: '', bookend: '', arcadarr_default: 'http://arcadarr.test:5055' },
      'PUT /api/settings/links': { arcadarr: '', bookend: 'https://books.example.org', arcadarr_default: 'http://arcadarr.test:5055' },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const bookend = await screen.findByLabelText('Bookend');
    expect(screen.getByLabelText('Arcadarr')).toHaveAttribute('placeholder', 'http://arcadarr.test:5055');
    await user.type(bookend, 'https://books.example.org/');
    // Enter in a box saves the page, like Save changes.
    await user.keyboard('{Enter}');
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/links')).toEqual({ arcadarr: '', bookend: 'https://books.example.org/' });
    expect(bookend).toHaveValue('https://books.example.org');
  });
});

describe('Get a better copy', () => {
  const reasons = [
    { type: 'quality', label: 'Bad quality', note_needed: false },
    { type: 'audio', label: 'Wrong language', note_needed: false },
    { type: 'subtitles', label: 'Missing or wrong subtitles', note_needed: false },
    { type: 'wrong', label: 'Wrong file', note_needed: false },
    { type: 'other', label: 'Something else', note_needed: true },
  ];
  const choices = { reasons, per_day: 3, used: 0, left: 3, next_at: null };
  const reloaded = {
    kind: 'movie', title: 'The Matrix Reloaded', year: 2003, tmdb_id: 604, state: 'available', genres: [], cast: [], crew: [],
    rating: null, overview: null, poster: null,
  };

  it('asks for a better copy of a movie from its page', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/604': reloaded,
      'GET /api/requests/better': choices,
      'POST /api/requests/better': () => reply(201, { id: 12, title: 'The Matrix Reloaded', status: 'pending' }),
    });
    renderAt('/title/movie/604');
    const user = userEvent.setup();
    await fromMenu(user, 'The Matrix Reloaded', 'Get a better copy');
    await user.click(await screen.findByLabelText('Something else'));
    await user.click(screen.getByRole('button', { name: 'Ask for a better copy' }));
    expect(screen.getByRole('alert')).toHaveTextContent("Say a few words about what's wrong.");
    await user.click(screen.getByLabelText('Wrong language'));
    await user.type(screen.getByLabelText(/Anything else/), 'It is in German');
    await user.click(screen.getByRole('button', { name: 'Ask for a better copy' }));
    expect(await screen.findByText('Asked for a better copy of The Matrix Reloaded. An admin will look at it.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/better')).toEqual({
      kind: 'movie', reason: 'audio', note: 'It is in German', tmdb_id: 604,
    });
  });

  it('picks the episodes of a season, only ones on the server', async () => {
    const show = {
      kind: 'tv', title: 'Breaking Bad', tmdb_id: 1396, tvdb_id: 81189, state: 'available', genres: [], cast: [], crew: [],
      rating: null, seasons: [{ season_number: 1, state: 'available' }], overview: null, poster: null,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tv/1396': show,
      'GET /api/requests/better': choices,
      'GET /api/problems/episodes?tvdb_id=81189': [
        { season: 1, episodes: [{ episode: 1, title: 'Pilot', has_file: true }, { episode: 2, title: 'Cat', has_file: false }] },
        { season: 2, episodes: [{ episode: 1, title: 'Seven Thirty-Seven', has_file: true }, { episode: 2, title: 'Grilled', has_file: true }] },
        { season: 3, episodes: [{ episode: 1, title: 'No Mas', has_file: false }] },
      ],
      'POST /api/requests/better': () => reply(201, { id: 13, title: 'Breaking Bad', status: 'approved' }),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await fromMenu(user, 'Breaking Bad', 'Get a better copy');
    const season = await screen.findByLabelText('Season');
    expect(within(season).getAllByRole('option').map((o) => o.textContent)).toEqual(['Season 1', 'Season 2']);
    expect(season).toHaveValue('2');
    await user.click(screen.getByLabelText('Bad quality'));
    await user.click(screen.getByLabelText('2. Grilled'));
    await user.click(screen.getByRole('button', { name: 'Ask for a better copy' }));
    expect(await screen.findByText('Looking for a better copy of Breaking Bad now.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/better')).toEqual({
      kind: 'tv', reason: 'quality', note: null, tvdb_id: 81189, season: 2, episodes: [2],
    });
    // A season with one episode not there only offers the one that is.
    await fromMenu(user, 'Breaking Bad', 'Get a better copy');
    await user.selectOptions(await screen.findByLabelText('Season'), '1');
    expect(screen.getByLabelText('1. Pilot')).toBeInTheDocument();
    expect(screen.queryByLabelText('2. Cat')).not.toBeInTheDocument();
  });

  it('says when the day’s better copies are used up', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/604': reloaded,
      'GET /api/requests/better': { ...choices, used: 3, left: 0 },
    });
    renderAt('/title/movie/604');
    const user = userEvent.setup();
    await fromMenu(user, 'The Matrix Reloaded', 'Get a better copy');
    expect(await screen.findByText("You've asked for your 3 better copies for today.")).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ask for a better copy' })).toBeDisabled();
  });

  it('shows better copies and single episodes on My requests, and offers one for what is there', async () => {
    const redo = {
      ...pendingReq, id: 21, kind: 'tv', title: 'Breaking Bad', tvdb_id: 81189, seasons: [2], status: 'pending',
      episodes: [{ season: 2, episodes: [3, 5] }], redo: { type: 'audio', label: 'Wrong language', note: 'German' },
      badge: { stage: 'pending' },
    };
    const there = { ...pendingReq, id: 22, title: 'The Matrix Reloaded', tmdb_id: 604, status: 'available', badge: { stage: 'available' } };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([redo, there]),
      'GET /api/live?ids=21&since=-1&wait=0': () => new Promise(() => {}),
      'GET /api/requests/better': choices,
      'POST /api/requests/better': () => reply(201, { id: 23, title: 'The Matrix Reloaded', status: 'pending' }),
    });
    renderAt('/requests');
    const user = userEvent.setup();
    expect(await screen.findByText('Breaking Bad, S2: E3, E5')).toBeInTheDocument();
    expect(screen.getByText('Wrong language: German')).toBeInTheDocument();
    // A better copy can't have another asked for, or a report of its own.
    expect(screen.getAllByRole('button', { name: /^Get a better copy of/ })).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Get a better copy of The Matrix Reloaded' }));
    await user.click(await screen.findByLabelText('Bad quality'));
    await user.click(screen.getByRole('button', { name: 'Ask for a better copy' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Asked for a better copy of The Matrix Reloaded.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests/better')).toEqual({ kind: 'movie', reason: 'quality', note: null, tmdb_id: 604 });
  });

  it('sets how many better copies a day on Settings', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null }, better_per_day: 3 },
      'PUT /api/settings/limits': () => reply(200, { days: 7, defaults: { movie: null, tv: null, book: null, game: null }, better_per_day: 1 }),
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
    });
    renderAt('/settings/requests');
    const user = userEvent.setup();
    const box = await screen.findByLabelText('Better copies a day');
    expect(box).toHaveValue('3');
    await user.clear(box);
    await user.type(box, '1');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/limits').better_per_day).toBe(1);
  });
});

describe('Episode requests', () => {
  const show = {
    kind: 'tv', tmdb_id: 1396, tvdb_id: 81189, title: 'Breaking Bad', original_title: null, year: 2008, last_year: 2013,
    tagline: null, overview: null, poster: null, backdrop: null, genres: [], rating: null, votes: 0, trailer: null,
    imdb_id: null, runtime: null, certification: null, season_count: 2, episode_count: 20, requestable: true,
    state: 'partial', mine: false, joinable: false, cast: [], crew: [],
    seasons: [
      { number: 1, name: 'Season 1', state: 'partial', complete: false, mine: false, joinable: false },
      { number: 2, name: 'Season 2', state: 'none', complete: false, mine: false, joinable: false },
    ],
  };
  const ep = (episode, title, stage, extra = {}) => ({
    episode, title, air_date: '2008-01-20', badge: { stage }, has_file: stage === 'available', free: false,
    mine: false, joinable: false, ...extra,
  });
  const seasonOne = {
    season: 1, in_library: true, missing: 1,
    episodes: [
      ep(1, 'Pilot', 'available'),
      ep(2, "Cat's in the Bag", 'missing', { free: true }),
      ep(3, 'And the Bag', 'searching', { joinable: true }),
      ep(4, 'Cancer Man', 'unreleased', { free: true, air_date: '2099-01-01', badge: { stage: 'unreleased', release: '2099-01-01' } }),
    ],
  };
  const SEASON_1 = 'GET /api/title/tvdb/81189/season/1?tmdb_id=1396';
  const asked = (body) => reply(201, { id: 30, kind: 'tv', title: 'Breaking Bad', status: 'pending', ...body });

  it("shows a season's episodes with their own badges and asks for the ticked ones", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tv/1396': show,
      [SEASON_1]: seasonOne,
      'POST /api/requests': () => asked(),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Season 1 episodes' }));
    const list = await screen.findByRole('list', { name: 'Season 1 episodes' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining('PilotJan 20, 2008Available'),
      expect.stringContaining("Cat's in the BagJan 20, 2008Missing"),
      expect.stringContaining('And the BagJan 20, 2008Searching'),
      expect.stringContaining('Cancer ManJan 1, 2099Not released yet'),
    ]);
    expect(screen.getByLabelText('Episode 1: Pilot')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Missing this season (1)' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Request episodes' })).toBeDisabled();

    await user.click(screen.getByLabelText("Episode 2: Cat's in the Bag"));
    await user.click(screen.getByLabelText('Episode 4: Cancer Man'));
    await user.click(screen.getByRole('button', { name: 'Request 2 episodes' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Breaking Bad is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'tv', tvdb_id: 81189, episodes: { 1: [2, 4] } });
  });

  it("ticking only an episode someone asked for says Notify me", async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tv/1396': show,
      [SEASON_1]: seasonOne,
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Season 1 episodes' }));
    await user.click(await screen.findByLabelText('Episode 3: And the Bag'));
    expect(screen.getByRole('button', { name: 'Notify me' })).toBeEnabled();
  });

  it('asks for the missing episodes of a season, or of the whole show', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tv/1396': show,
      [SEASON_1]: seasonOne,
      'POST /api/requests': () => asked({ status: 'approved' }),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'All missing episodes' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Breaking Bad is requested and on its way.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'tv', tvdb_id: 81189, missing: 'all' });

    await user.click(screen.getByRole('button', { name: 'Season 1 episodes' }));
    await user.click(await screen.findByRole('button', { name: 'Missing this season (1)' }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests' && i?.method === 'POST')).toHaveLength(2));
    const second = fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests' && i?.method === 'POST')[1];
    expect(JSON.parse(second[1].body)).toEqual({ kind: 'tv', tvdb_id: 81189, missing: 1 });
  });

  it('says which episodes a request is for, and lets them be changed while it waits', async () => {
    const picked = {
      id: 31, kind: 'tv', title: 'Breaking Bad', year: 2008, status: 'pending', user: 'kid', seasons: [2], error: null,
      editable: true, episodes: [{ season: 2, episodes: [3, 5] }], episodes_missing: false,
    };
    const missing = {
      ...picked, id: 32, seasons: [1], episodes: [{ season: 1, episodes: [4, 5, 6, 7] }], episodes_missing: true,
      editable: false,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([picked, missing]),
      'GET /api/requests/31/edit': {
        id: 31, kind: 'tv', title: 'Breaking Bad', seasons: null, quality_profile_id: null, root_folder: null,
        episodes: [{
          season: 2,
          episodes: [
            { episode: 1, title: 'Seven Thirty-Seven', chosen: false, free: false, has_file: true },
            { episode: 3, title: 'Bit by a Dead Bee', chosen: true, free: true, has_file: false },
            { episode: 4, title: 'Down', chosen: false, free: false, has_file: false },
            { episode: 5, title: 'Breakage', chosen: true, free: true, has_file: false },
          ],
        }],
      },
      'PATCH /api/requests/31': () => reply(200, picked),
    });
    renderAt('/requests');
    const user = userEvent.setup();
    expect(await screen.findByText('Breaking Bad, S2: E3, E5')).toBeInTheDocument();
    expect(screen.getByText('Breaking Bad, S1: 4 missing episodes')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Change the episodes of Breaking Bad' }));
    const form = await screen.findByRole('form', { name: 'Change Breaking Bad' });
    expect(within(form).getByLabelText(/1\. Seven Thirty-Seven/)).toBeDisabled();
    expect(within(form).getByText('(on the server)')).toBeInTheDocument();
    expect(within(form).getByText('(asked for)')).toBeInTheDocument();
    await user.click(within(form).getByLabelText(/5\. Breakage/));
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Changed Breaking Bad.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PATCH', '/api/requests/31')).toEqual({ episodes: { 2: [3] } });
  });
});

describe('No longer needed', () => {
  const asked = 'Thanks. It’s on the admins’ list, and nothing is removed until one of them says so.';
  const onServer = {
    kind: 'movie', title: 'The Matrix', year: 1999, tmdb_id: 603, state: 'available', genres: [], cast: [], crew: [],
    rating: null, overview: null, poster: null, free_up: { can: true, mine: null },
  };

  it('says a movie on the server is no longer needed, and takes it back', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': onServer,
      'POST /api/free-ups': () => reply(201, { id: 4, label: 'The Matrix (1999)' }),
      'DELETE /api/free-ups/4/mine': () => reply(204, null),
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    await fromMenu(user, 'The Matrix', 'No longer needed');
    expect(await screen.findByText(asked)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/free-ups')).toEqual({ kind: 'movie', tmdb_id: 603, season: null });
    await fromMenu(user, 'The Matrix', 'Still needed? Undo');
    expect(await screen.findByText('Taken back: it stays.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'More for The Matrix' }));
    expect(screen.getByRole('menuitem', { name: 'No longer needed' })).toBeInTheDocument();
  });

  it('has no button for what is not on the server', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': { ...onServer, state: 'none', free_up: { can: false, mine: null } },
    });
    renderAt('/title/movie/603');
    expect(await screen.findByRole('heading', { level: 1, name: 'The Matrix' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /no longer needed/ })).not.toBeInTheDocument();
    // Nothing else for the "…" menu either: no menu.
    expect(screen.queryByRole('button', { name: 'More for The Matrix' })).not.toBeInTheDocument();
  });

  it('picks one season of a show', async () => {
    const show = {
      kind: 'tv', title: 'Breaking Bad', year: 2008, tmdb_id: 1396, tvdb_id: 81189, state: 'partial', genres: [],
      cast: [], crew: [], rating: null, overview: null, poster: null, free_up: { can: true, mine: null },
      seasons: [
        { number: 1, name: 'Season 1', state: 'available', complete: true, mine: false, joinable: false, free_up: { can: true, mine: null } },
        { number: 2, name: 'Season 2', state: 'none', complete: false, mine: false, joinable: false, free_up: { can: false, mine: null } },
      ],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/tv/1396': show,
      'POST /api/free-ups': () => reply(201, { id: 7, label: 'Breaking Bad (2008), Season 1' }),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await fromMenu(user, 'Breaking Bad', 'No longer needed…');
    const list = screen.getByRole('list', { name: 'What of Breaking Bad is no longer needed' });
    expect(within(list).queryByText('Season 2')).not.toBeInTheDocument();
    await user.click(within(list).getByRole('button', { name: 'Breaking Bad season 1 is no longer needed' }));
    expect(await screen.findByText(asked)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/free-ups')).toEqual({ kind: 'tv', tvdb_id: 81189, season: 1 });
    expect(within(list).getByRole('button', { name: 'Undo no longer needed for Breaking Bad season 1' })).toBeInTheDocument();
    // Hide puts it away, and focus goes back to "…".
    await user.click(screen.getByRole('button', { name: 'Hide' }));
    expect(screen.queryByRole('list', { name: 'What of Breaking Bad is no longer needed' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'More for Breaking Bad' })).toHaveFocus();
  });

  it('is on My requests for what is ready, and shows Freed up', async () => {
    window.localStorage.removeItem('requestarr.myRequests');
    let mine = null;
    const ready = { ...pendingReq, id: 8, status: 'available', tmdb_id: 603 };
    const freed = { ...pendingReq, id: 9, title: 'Alien', year: 1979, status: 'freed', free_up: null };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: () => reply(200, minePage([{ ...ready, free_up: { can: true, mine } }, freed])),
      'POST /api/free-ups': () => {
        mine = 4;
        return reply(201, { id: 4, label: 'The Matrix (1999)' });
      },
    });
    renderAt('/requests');
    const user = userEvent.setup();
    // The row's status, and the filter's choice.
    expect(await screen.findAllByText('Freed up')).toHaveLength(2);
    await user.click(await screen.findByRole('button', { name: 'The Matrix is no longer needed' }));
    expect(await screen.findByText(asked)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/free-ups')).toEqual({ kind: 'movie', tmdb_id: 603, season: null });
    expect(await screen.findByRole('button', { name: 'Undo no longer needed for The Matrix' })).toHaveTextContent('Still needed');
  });

  it('lets an admin free up or keep what waits, with suggestions and warnings', async () => {
    const entry = {
      id: 3, kind: 'movie', tmdb_id: 603, tvdb_id: null, season: null, title: 'The Matrix', year: 1999, poster: null,
      label: 'The Matrix (1999)', size: 4_000_000_000, requested_by: ['kid'],
      asked_by: [{ name: 'kid', at: '2026-12-28T18:00:00+00:00' }],
      watched: [{ id: 2, name: 'kid', state: 'watched', episodes: 0, of: 0, last: '2026-11-01T18:00:00+00:00' }],
      created_at: '2026-12-28T18:00:00+00:00', error: null,
    };
    const suggestion = {
      ...entry, id: null, suggested: true, tmdb_id: 604, title: 'The Matrix Reloaded', year: 2003,
      label: 'The Matrix Reloaded (2003)', asked_by: [],
    };
    let freedIt = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/free-ups': () => reply(200, {
        waiting: freedIt ? [] : [entry], suggested: [suggestion], suggest: true,
        warnings: ["Sonarr's Recycling Bin isn't set, so freed files are deleted for good."],
        done: freedIt ? [{ id: 3, label: 'The Matrix (1999)', status: 'freed', size: 4_000_000_000, by: 'Boss', at: null }] : [],
      }),
      'POST /api/free-ups/3/free': () => {
        freedIt = true;
        return reply(200, { id: 3, status: 'freed', size: 4_000_000_000 });
      },
      'POST /api/free-ups/suggested': () => reply(200, { id: 5, status: 'kept', size: null }),
      'PUT /api/free-ups/settings': () => reply(200, { suggest: false }),
    });
    renderAt('/free-up');
    const user = userEvent.setup();
    expect(await screen.findByRole('link', { name: 'Free up space' })).toBeInTheDocument();
    expect(await screen.findByText(/Recycling Bin isn't set/)).toBeInTheDocument();
    const waiting = screen.getByRole('list', { name: 'Waiting to be freed up' });
    expect(within(waiting).getByText('4.0 GB on the server')).toBeInTheDocument();
    expect(within(waiting).getByText('Asked for by kid')).toBeInTheDocument();
    expect(within(waiting).getByText(/kid watched it, last/)).toBeInTheDocument();
    await user.click(within(waiting).getByRole('button', { name: 'Free up The Matrix (1999)' }));
    expect(within(waiting).getByText('Radarr stops looking for it, then deletes its files (4.0 GB).')).toBeInTheDocument();
    await user.click(within(waiting).getByRole('button', { name: 'Yes, free it up' }));
    expect(await screen.findByText('Freed up The Matrix (1999): 4.0 GB back.')).toBeInTheDocument();
    expect(await screen.findByText('Nothing waits to be freed up.')).toBeInTheDocument();
    expect(screen.getByText(/Freed up The Matrix \(1999\) \(4.0 GB\), by Boss/)).toBeInTheDocument();

    const suggested = screen.getByRole('list', { name: 'Suggested' });
    await user.click(within(suggested).getByRole('button', { name: 'Keep The Matrix Reloaded (2003)' }));
    expect(await screen.findByText('Kept The Matrix Reloaded (2003).')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/free-ups/suggested')).toEqual({ kind: 'movie', tmdb_id: 604, tvdb_id: null, action: 'keep' });
    await user.click(screen.getByRole('checkbox', { name: /Suggest what only one person asked for/ }));
    expect(bodyOf(fetchMock, 'PUT', '/api/free-ups/settings')).toEqual({ suggest: false });
  });
});

describe('Watch as you go', () => {
  const law = {
    kind: 'tv', title: 'Law & Order', year: 1990, tmdb_id: 549, tvdb_id: 72368, state: 'none', genres: [], cast: [],
    crew: [], rating: null, overview: null, poster: null, requestable: true, mine: false, joinable: false,
    seasons: [1, 2, 3, 4, 5, 6].map((n) => ({ number: n, name: `Season ${n}`, state: 'none', complete: false, mine: false, joinable: false })),
  };
  const linked = { ...kid, watch_along: true };

  it('asks for a long show a season at a time', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(linked),
      'GET /api/title/tv/549': law,
      'POST /api/requests': () => reply(201, { id: 40, title: 'Law & Order', status: 'pending' }),
    });
    renderAt('/title/tv/549');
    const user = userEvent.setup();
    const how = await screen.findByRole('radiogroup', { name: 'How to get Law & Order' });
    expect(within(how).getByRole('radio', { name: 'All seasons' })).toBeChecked();
    await user.click(within(how).getByRole('radio', { name: 'Watch as you go' }));
    expect(screen.queryByRole('checkbox', { name: 'Season 3' })).not.toBeInTheDocument();
    expect(screen.getByText(/Each time you finish one on Plex, the next downloads/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request with Watch as you go' }));
    await vi.waitFor(() =>
      expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'tv', tvdb_id: 72368, seasons: [], along: true }),
    );
  });

  it('is not offered without a Plex link, or for a short show', async () => {
    mockFetch({ 'GET /api/auth/status': status(kid), 'GET /api/title/tv/549': law });
    const { unmount } = renderAt('/title/tv/549');
    expect(await screen.findByRole('checkbox', { name: 'Season 3' })).toBeInTheDocument();
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
    unmount();
    mockFetch({
      'GET /api/auth/status': status(linked),
      'GET /api/title/tv/549': { ...law, seasons: law.seasons.slice(0, 3) },
    });
    renderAt('/title/tv/549');
    expect(await screen.findByRole('checkbox', { name: 'Season 3' })).toBeInTheDocument();
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
  });

  it('says where a request stands on My requests', async () => {
    window.localStorage.removeItem('requestarr.myRequests');
    const req = {
      ...pendingReq, id: 40, kind: 'tv', title: 'Law & Order', year: 1990, seasons: [2, 3], status: 'approved',
      along: { through: 3, total: 38, next: 2, paused: false, done: false, line: 'Season 3 of 38 – next downloads when you finish Season 2' },
    };
    mockFetch({ 'GET /api/auth/status': status(linked), [MINE]: minePage([req]) });
    renderAt('/requests');
    expect(await screen.findByText('Law & Order, Watch as you go')).toBeInTheDocument();
    expect(screen.getByText('Season 3 of 38 – next downloads when you finish Season 2')).toBeInTheDocument();
  });

  it('has its settings for admins', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/media': {
        plex: { account: null, machine_id: null, server_name: null, signin: false, new_profiles: true, ready: false, connected: false, linked: 0 },
        jellyfin: { url: null, server_id: null, server_name: null, signin: false, new_profiles: true, ready: false, api_key_set: false, linked: 0 },
        emby: { url: null, server_id: null, server_name: null, signin: false, new_profiles: true, ready: false, api_key_set: false, linked: 0 },
      },
      'GET /api/settings/watching': { on: true, plex: false, read_at: null, profiles: [], unmatched: [], owner: null },
      'GET /api/settings/along': { ahead: 1, pause_weeks: 3, auto_free: false },
      'PUT /api/settings/along': (init) => reply(200, JSON.parse(init.body)),
    });
    renderAt('/settings/sign-in');
    const box = await screen.findByRole('region', { name: 'Watch as you go' });
    const user = userEvent.setup();
    await user.selectOptions(await within(box).findByLabelText('Seasons ahead'), '2');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/along')).toEqual({ ahead: 2, pause_weeks: 3, auto_free: false }));
    // Weeks out of range wait with the reason, and nothing more is sent.
    const weeks = within(box).getByLabelText('Pause after this many weeks without watching');
    await user.clear(weeks);
    await user.type(weeks, '99');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await within(box).findByRole('alert')).toHaveTextContent('Pause after 1 to 52 weeks.');
    expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/settings/along' && i?.method === 'PUT')).toHaveLength(1);
  });
});

describe('What a role allows', () => {
  const RIGHTS = { approve: false, see_others: false, report: true, better: true, free: true, along: true };
  const onServer = {
    kind: 'movie', tmdb_id: 603, title: 'The Matrix', year: 1999, poster: null, genres: [], rating: null,
    requestable: true, state: 'available', mine: false, joinable: false, cast: [], crew: [], imdb_id: null,
    trailer: null, overview: null,
  };

  it('hides what the role turns off', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS, report: false, better: false } }),
      'GET /api/title/movie/603': onServer,
    });
    renderAt('/title/movie/603');
    expect(await screen.findByText('On the server')).toBeInTheDocument();
    // Nothing left for the "…" menu.
    expect(screen.queryByRole('button', { name: 'More for The Matrix' })).not.toBeInTheDocument();
  });

  it('keeps Report a problem in the menu when Get a better copy is off', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS, better: false } }),
      'GET /api/title/movie/603': onServer,
    });
    renderAt('/title/movie/603');
    await userEvent.setup().click(await screen.findByRole('button', { name: 'More for The Matrix' }));
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Report a problem']);
  });

  it('works the "…" menu and what it opens from the keyboard', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: RIGHTS }),
      'GET /api/title/movie/603': onServer,
      'GET /api/problems/types': { types: [] },
      'GET /api/requests/better': { reasons: [], used: 0, left: 3 },
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    const more = await screen.findByRole('button', { name: 'More for The Matrix' });
    more.focus();
    await user.keyboard('{Enter}');
    const items = screen.getAllByRole('menuitem');
    expect(items[0]).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(items[1]).toHaveFocus();
    await user.keyboard('{Home}');
    expect(items[0]).toHaveFocus();
    await user.keyboard('{End}');
    expect(items.at(-1)).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(more).toHaveFocus();
    // Report a problem opens under the row, takes focus, and Esc closes it.
    await user.keyboard('{Enter}');
    screen.getByRole('menuitem', { name: 'Report a problem' }).focus();
    await user.keyboard('{Enter}');
    const box = await screen.findByRole('group', { name: 'Report a problem with The Matrix' });
    await waitFor(() => expect(box).toHaveFocus());
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('group', { name: 'Report a problem with The Matrix' })).not.toBeInTheDocument();
    expect(more).toHaveFocus();
  });

  it('opens the "…" menu to the right when the button is near the left edge', async () => {
    mockFetch({ 'GET /api/auth/status': status({ ...kid, rights: RIGHTS }), 'GET /api/title/movie/603': onServer });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    const more = await screen.findByRole('button', { name: 'More for The Matrix' });
    const at = vi.spyOn(more, 'getBoundingClientRect').mockReturnValue({ left: 16, right: 56, top: 0, bottom: 40, width: 40, height: 40 });
    await user.click(more);
    expect(screen.getByRole('menu')).toHaveClass('left-0');
    await user.keyboard('{Escape}');
    at.mockReturnValue({ left: 700, right: 740, top: 0, bottom: 40, width: 40, height: 40 });
    await user.click(more);
    expect(screen.getByRole('menu')).toHaveClass('right-0');
  });

  it("lists everyone's requests for a role that sees them", async () => {
    window.localStorage.removeItem('requestarr.myRequests');
    const theirs = { ...pendingReq, id: 31, user: 'sam', user_id: 3, title: 'Dune', status: 'pending' };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS, see_others: true } }),
      [MINE]: minePage([]),
      [`${MINE}&whose=everyone`]: minePage([theirs]),
    });
    renderAt('/requests');
    expect(await screen.findByText("You haven't requested anything yet.")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText('Whose'), "Everyone's");
    expect(await screen.findByRole('heading', { name: "Everyone's requests" })).toBeInTheDocument();
    expect(await screen.findByText('sam')).toBeInTheDocument();
    // Someone else's request is only to look at.
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('whose=everyone'))).toBe(true);
  });

  it("doesn't offer everyone's requests to a role that can't see them", async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: RIGHTS }),
      [MINE]: minePage([]),
    });
    renderAt('/requests');
    expect(await screen.findByText("You haven't requested anything yet.")).toBeInTheDocument();
    expect(screen.queryByLabelText('Whose')).not.toBeInTheDocument();
  });
});

describe('Several servers and 4K', () => {
  const movie = {
    kind: 'movie', tmdb_id: 603, title: 'The Matrix', original_title: null, year: 1999, date: '1999-03-30',
    tagline: null, overview: 'A hacker learns what the world really is.', poster: null, backdrop: null, genres: [],
    rating: null, votes: 0, tmdb_status: 'Released', trailer: null, imdb_id: null, runtime: 136, certification: null,
    requestable: true, state: 'available', mine: false, joinable: false, cast: [], crew: [],
  };

  it('asks for a movie in 4K and then says where it stands', async () => {
    let asked = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds_4k: ['movie'] },
      'GET /api/title/movie/603': () => reply(200, {
        ...movie, four_k: asked ? { state: 'requested', mine: true } : { state: 'none', mine: false },
      }),
      'POST /api/requests': () => {
        asked = true;
        return reply(201, { id: 9, title: 'The Matrix', status: 'pending', is_4k: true });
      },
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Request The Matrix in 4K' }));
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 603, four_k: true });
    expect(await screen.findByText('In 4K: you asked for it')).toBeInTheDocument();
    expect(screen.getByText('On the server')).toBeInTheDocument();
  });

  it('offers a show its 4K seasons, without Watch as you go', async () => {
    const show = {
      ...movie, kind: 'tv', tmdb_id: 1396, tvdb_id: 81189, title: 'Breaking Bad', state: 'available', runtime: 47,
      seasons: [
        { number: 1, name: 'Season 1', state: 'available', complete: true, mine: false, joinable: false },
        { number: 2, name: 'Season 2', state: 'available', complete: true, mine: false, joinable: false },
      ],
      four_k: { state: 'partial', mine: false, seasons: [{ number: 1, state: 'available' }, { number: 2, state: 'none' }] },
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status({ ...kid, watch_along: true }), kinds_4k: ['tv'] },
      'GET /api/title/tv/1396': show,
      'POST /api/requests': reply(201, { id: 9, title: 'Breaking Bad', status: 'pending', is_4k: true }),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    expect(await screen.findByText('In 4K: partly on the server')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request Breaking Bad in 4K' }));
    expect(screen.queryByText('Watch as you go')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request season in 4K' }));
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'tv', tvdb_id: 81189, seasons: [2], four_k: true });
  });

  it('marks 4K requests on My requests', async () => {
    window.localStorage.removeItem('requestarr.myRequests');
    mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([{ ...pendingReq, is_4k: true }]),
    });
    renderAt('/requests');
    expect(await screen.findByText('The Matrix (1999), in 4K')).toBeInTheDocument();
  });

  // DESIGN-RULES A3.6: green only after a good answer in the last few
  // minutes; red with since when; grey while it's asked.
  describe('Connected pill', () => {
    const hd = {
      id: 1, service: 'radarr', name: 'Radarr', url: 'http://radarr.test', root_folder: '/movies', quality_profile_id: 4,
      quality_profile_name: 'HD-1080p', minimum_availability: 'released', api_key_set: true, ready: true, is_4k: false, is_default: true,
    };
    const bindarr = { url: 'http://bindarr.test', api_key_set: true, ready: true };
    const routes = (reach) => ({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, bindarr, servers: { radarr: [hd], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      ...(reach === undefined ? {} : { 'GET /api/settings/reach': reach }),
    });

    it('turns red with since when an app stops answering', async () => {
      const since = new Date();
      since.setHours(14, 10, 0, 0);
      mockFetch(routes({
        servers: { 1: { state: 'down', since: since.toISOString(), why: 'unreachable' } },
        bindarr: { state: 'down', since: since.toISOString(), why: 'key' },
      }));
      renderAt('/settings/connections');
      expect(await screen.findByText("Can't reach Radarr since 2:10 PM")).toBeInTheDocument();
      expect(screen.getByText('API key turned down since 2:10 PM')).toBeInTheDocument();
      expect(screen.queryByText('Connected')).not.toBeInTheDocument();
      expect(document.getElementById('radarr')).toHaveClass('border-red-500/60');
    });

    it('says when something else answers at the address', async () => {
      const since = new Date();
      since.setHours(14, 10, 0, 0);
      mockFetch(routes({ servers: { 1: { state: 'down', since: since.toISOString(), why: 'address' } }, bindarr: { state: 'ok' } }));
      renderAt('/settings/connections');
      expect(await screen.findByText('Wrong address since 2:10 PM')).toBeInTheDocument();
    });

    it('keeps only the newest answer, and the last one on a failed refresh', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
        const answers = [];
        mockFetch({ ...routes(), 'GET /api/settings/reach': () => new Promise((done) => answers.push(done)) });
        renderAt('/settings/connections');
        await waitFor(() => expect(answers).toHaveLength(1));
        answers[0](json({ servers: { 1: { state: 'ok' } }, bindarr: { state: 'ok' } }));
        expect(await screen.findAllByText('Connected')).toHaveLength(2);
        // A slow ask (a down app), then a newer one that answers first.
        await act(() => vi.advanceTimersByTimeAsync(60000));
        await act(() => vi.advanceTimersByTimeAsync(60000));
        await waitFor(() => expect(answers).toHaveLength(3));
        answers[2](json({ servers: { 1: { state: 'ok' } }, bindarr: { state: 'ok' } }));
        answers[1](json({ servers: { 1: { state: 'down', since: new Date().toISOString(), why: 'unreachable' } }, bindarr: { state: 'ok' } }));
        await act(() => vi.advanceTimersByTimeAsync(10));
        expect(screen.queryByText(/^Can't reach Radarr since/)).not.toBeInTheDocument();
        expect(screen.getAllByText('Connected')).toHaveLength(2);
        // A refresh that fails keeps what it showed.
        await act(() => vi.advanceTimersByTimeAsync(60000));
        await waitFor(() => expect(answers).toHaveLength(4));
        answers[3](json({ detail: 'down' }, 500));
        await act(() => vi.advanceTimersByTimeAsync(10));
        expect(screen.getAllByText('Connected')).toHaveLength(2);
      } finally {
        vi.useRealTimers();
      }
    });

    it('asks again when the page comes back into view, not while it is hidden', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const hidden = vi.spyOn(document, 'hidden', 'get');
      try {
        const fetchMock = mockFetch(routes({ servers: { 1: { state: 'ok' } }, bindarr: { state: 'ok' } }));
        const asks = () => fetchMock.mock.calls.filter(([u]) => u === '/api/settings/reach').length;
        const { unmount } = renderAt('/settings/connections');
        expect(await screen.findAllByText('Connected')).toHaveLength(2);
        hidden.mockReturnValue(true);
        await act(() => vi.advanceTimersByTimeAsync(120000));
        expect(asks()).toBe(1);
        hidden.mockReturnValue(false);
        act(() => document.dispatchEvent(new Event('visibilitychange')));
        await waitFor(() => expect(asks()).toBe(2));
        // Gone from the page: no more asking.
        unmount();
        await act(() => vi.advanceTimersByTimeAsync(120000));
        act(() => document.dispatchEvent(new Event('visibilitychange')));
        expect(asks()).toBe(2);
      } finally {
        hidden.mockRestore();
        vi.useRealTimers();
      }
    });

    it("is grey while it asks, and shows nothing when it can't find out", async () => {
      let answer;
      mockFetch({ ...routes(), 'GET /api/settings/reach': () => new Promise((done) => { answer = done; }) });
      renderAt('/settings/connections');
      expect(await screen.findAllByText('Checking…')).toHaveLength(2);
      answer(new Response(JSON.stringify({ detail: 'down' }), { status: 500, headers: { 'Content-Type': 'application/json' } }));
      await waitFor(() => expect(screen.queryByText('Checking…')).not.toBeInTheDocument());
      expect(screen.queryByText('Connected')).not.toBeInTheDocument();
    });

    it('asks again each minute while the page is open', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        let reply = { servers: { 1: { state: 'ok' } }, bindarr: { state: 'ok' } };
        const fetchMock = mockFetch({ ...routes(), 'GET /api/settings/reach': () => Promise.resolve(new Response(JSON.stringify(reply), { headers: { 'Content-Type': 'application/json' } })) });
        renderAt('/settings/connections');
        expect(await screen.findAllByText('Connected')).toHaveLength(2);
        reply = { servers: { 1: { state: 'down', since: new Date().toISOString(), why: 'error' } }, bindarr: { state: 'ok' } };
        await act(() => vi.advanceTimersByTimeAsync(60000));
        expect(await screen.findByText(/^Errors since /)).toBeInTheDocument();
        expect(fetchMock.mock.calls.filter(([u]) => u === '/api/settings/reach').length).toBe(2);
      } finally {
        vi.useRealTimers();
      }
    });
  });

  it('lists each Radarr, adds a 4K one and picks the default', async () => {
    const hd = {
      id: 1, service: 'radarr', name: 'Radarr', url: 'http://radarr.test', root_folder: '/movies', quality_profile_id: 4,
      quality_profile_name: 'HD-1080p', minimum_availability: 'released', api_key_set: true, ready: true, is_4k: false, is_default: true,
    };
    const anime = { ...hd, id: 2, name: 'Radarr anime', url: 'http://anime.test', is_default: false };
    const uhd = { ...hd, id: 3, name: 'Radarr 4K', url: 'http://uhd.test', is_4k: true, is_default: true };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, servers: { radarr: [hd, anime], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      'POST /api/settings/services/radarr/test': {
        version: '5.0.0', root_folders: [{ path: '/movies', free_space: 1 }], quality_profiles: [{ id: 4, name: 'HD-1080p' }],
      },
      'POST /api/settings/servers/radarr': { radarr: [hd, anime, uhd], sonarr: [] },
      'POST /api/settings/servers/2/default': { radarr: [{ ...anime, is_default: true }, { ...hd, is_default: false }, uhd], sonarr: [] },
      'GET /api/settings/reach': { servers: { 1: { state: 'ok' }, 2: { state: 'ok' }, 3: { state: 'ok' } } },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    expect(await screen.findByRole('heading', { name: /Radarr anime/ })).toBeInTheDocument();
    expect(await screen.findAllByText('Connected')).toHaveLength(2);
    expect(screen.getByText('Default')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Add a 4K Radarr' }));
    // A new server is only its window until it's saved.
    const adding = screen.getByRole('dialog');
    expect(within(adding).getByLabelText('Radarr name')).toHaveFocus();
    expect(within(adding).queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument();
    await user.type(within(adding).getByLabelText('Radarr name'), 'Radarr 4K');
    expect(within(adding).getByLabelText('For 4K requests (only those)')).toBeChecked();
    await user.type(within(adding).getByLabelText('Radarr address'), 'http://uhd.test');
    await user.type(within(adding).getByLabelText('Radarr API key'), 'pasted-key');
    await user.click(within(adding).getByRole('button', { name: 'Test' }));
    expect(await within(adding).findByText('Connected to Radarr 5.0.0.')).toBeInTheDocument();
    await user.click(within(adding).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('4K · Default')).toBeInTheDocument();
    expect(await screen.findAllByText('Connected')).toHaveLength(3);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/servers/radarr')).toEqual({
      url: 'http://uhd.test', api_key: 'pasted-key', root_folder: '/movies', quality_profile_id: 4,
      minimum_availability: 'released', name: 'Radarr 4K', is_4k: true, tags: [], tag_requester: false,
      anime_root_folder: null, anime_quality_profile_id: null, anime_tags: [],
    });
    await user.click(screen.getByRole('button', { name: 'Make it the default' }));
    await vi.waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/api/settings/servers/2/default')).toBe(true));
  });

  it("saves a server's tags and tagging who asked", async () => {
    const hd = {
      id: 1, service: 'radarr', name: 'Radarr', url: 'http://radarr.test', root_folder: '/movies', quality_profile_id: 4,
      quality_profile_name: 'HD-1080p', minimum_availability: 'released', api_key_set: true, ready: true, is_4k: false,
      is_default: true, tags: [], tag_requester: false,
    };
    const anime = { ...hd, id: 2, name: 'Radarr anime', url: 'http://anime.test', is_default: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, servers: { radarr: [hd, anime], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/routing': { rules: [], servers: [], users: [], roles: [], languages: [], genres: { movie: [], tv: [] } },
      'PUT /api/settings/servers/2': (init) => reply(200, {
        radarr: [hd, { ...anime, ...JSON.parse(init.body), tags: ['anime', 'kids'] }], sonarr: [],
      }),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Edit Radarr anime' }));
    await user.type(screen.getByLabelText('Radarr anime tags'), 'Anime, kids');
    await user.click(screen.getByLabelText('Also tag who asked (like 7-mom)'));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/servers/2')).toMatchObject({
      tags: ['Anime', 'kids'], tag_requester: true,
    }));
    expect(await screen.findByText('anime, kids, who asked')).toBeInTheDocument();
  });

  it('offers 4K on a role once a 4K server takes it', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/roles': { ...ROLES_REPLY, kinds_4k: ['movie'] },
      'PATCH /api/roles/3': (init) => reply(200, { ...ROLES_REPLY.roles[2], ...JSON.parse(init.body) }),
    });
    renderAt('/settings/roles');
    const user = userEvent.setup();
    const kids = await screen.findByRole('region', { name: 'Kids role' });
    await user.click(within(kids).getByLabelText('Ask for movies and shows in 4K (Kids)'));
    await user.click(within(kids).getByLabelText('Movies: Approved without asking in 4K (Kids)'));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PATCH', '/api/roles/3')).toMatchObject({
      four_k: true, auto_4k_kinds: ['movie'],
    }));
  });
});

describe('Where requests go', () => {
  const hd = {
    id: 1, service: 'radarr', name: 'Radarr', url: 'http://radarr.test', root_folder: '/movies', quality_profile_id: 4,
    quality_profile_name: 'HD-1080p', minimum_availability: 'released', api_key_set: true, ready: true, is_4k: false,
    is_default: true, tags: [], tag_requester: false,
  };
  const anime = { ...hd, id: 2, name: 'Radarr anime', is_default: false };
  const page = (rules = []) => ({
    rules,
    servers: [
      { id: 1, service: 'radarr', name: 'Radarr', is_4k: false, ready: true },
      { id: 2, service: 'radarr', name: 'Radarr anime', is_4k: false, ready: true },
      { id: 5, service: 'sonarr', name: 'Sonarr', is_4k: false, ready: true },
    ],
    users: [{ id: 7, name: 'Mom' }],
    roles: [{ id: 3, name: 'Kids' }],
    languages: ['en', 'ja'],
    genres: { movie: [{ id: 16, name: 'Animation' }, { id: 28, name: 'Action' }], tv: [{ id: 18, name: 'Drama' }] },
  });
  const made = {
    id: 9, name: 'Anime movies', on: true, server_id: 2, genres: [16], languages: ['ja'],
    keywords: [{ id: 210024, name: 'anime' }], user_ids: [], role_ids: [], quality_profile_id: 7,
    quality_profile_name: 'Space saver', root_folder: '/anime', tags: ['anime'],
  };

  it('warns before a rule left with no roles goes back on, and removes it from its window', async () => {
    // Turned off when the only role it named was removed.
    const off = { ...made, on: false, genres: [], languages: [], keywords: [] };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, servers: { radarr: [hd, anime], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/routing': page([off]),
      'GET /api/settings/routing/servers/2/options': { quality_profiles: [{ id: 7, name: 'Space saver' }], root_folders: ['/anime'] },
      'DELETE /api/settings/routing/9': page(),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Where requests go' });
    await user.click(await within(card).findByRole('button', { name: 'Edit the rule Anime movies' }));
    const form = screen.getByRole('dialog', { name: 'Edit the rule Anime movies' });
    expect(within(form).queryByRole('status')).not.toBeInTheDocument();
    await user.click(within(form).getByLabelText('Rule is on'));
    expect(within(form).getByRole('status')).toHaveTextContent("No roles or users are picked, so once it's on it takes requests from everyone.");
    await user.click(within(form).getByLabelText('Kids'));
    expect(within(form).queryByRole('status')).not.toBeInTheDocument();
    await user.click(within(form).getByRole('button', { name: 'Remove' }));
    await user.click(within(await screen.findByRole('alertdialog', { name: 'Remove the rule Anime movies?' })).getByRole('button', { name: 'Remove rule' }));
    expect(await screen.findByText('The rule Anime movies is removed.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/settings/routing/9' && i?.method === 'DELETE')).toBe(true);
  });

  it("says in the rule's window when Remove fails", async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, servers: { radarr: [hd, anime], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/routing': page([made]),
      'GET /api/settings/routing/servers/2/options': { quality_profiles: [{ id: 7, name: 'Space saver' }], root_folders: ['/anime'] },
      'DELETE /api/settings/routing/9': () => reply(500, { detail: 'The database is busy. Try again.' }),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Where requests go' });
    await user.click(await within(card).findByRole('button', { name: 'Edit the rule Anime movies' }));
    const form = screen.getByRole('dialog', { name: 'Edit the rule Anime movies' });
    await user.click(within(form).getByRole('button', { name: 'Remove' }));
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Remove rule' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent('The database is busy. Try again.');
    expect(within(card).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('adds a rule with conditions and picks', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, servers: { radarr: [hd, anime], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/routing': page(),
      'GET /api/settings/routing/servers/1/options': { quality_profiles: [{ id: 4, name: 'HD-1080p' }], root_folders: ['/movies'] },
      'GET /api/settings/routing/servers/2/options': {
        quality_profiles: [{ id: 4, name: 'HD-1080p' }, { id: 7, name: 'Space saver' }], root_folders: ['/movies', '/anime'],
      },
      'GET /api/settings/routing/keywords?q=anime': [{ id: 210024, name: 'anime' }, { id: 287501, name: 'anime adaptation' }],
      'POST /api/settings/routing': page([made]),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Where requests go' });
    await user.click(await within(card).findByRole('button', { name: 'Add a rule' }));
    const form = screen.getByRole('dialog', { name: 'New rule' });
    expect(within(form).getByLabelText('Rule name')).toHaveFocus();
    // A rule isn't a connection: no Test, and nothing to remove yet.
    expect(within(form).queryByRole('button', { name: 'Test' })).not.toBeInTheDocument();
    expect(within(form).queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument();
    expect(within(form).getByRole('group', { name: 'When' })).toBeInTheDocument();
    await user.type(within(form).getByLabelText('Rule name'), 'Anime movies');
    await user.selectOptions(within(form).getByLabelText('Send to'), '2');
    await user.click(within(form).getByLabelText('Animation'));
    await user.click(within(form).getByLabelText(/Japanese/));
    await user.type(within(form).getByLabelText('Find a keyword'), 'anime');
    await user.click(within(form).getByRole('button', { name: 'Find' }));
    await user.click(await within(form).findByRole('button', { name: 'Add anime' }));
    await within(form).findByRole('option', { name: 'Space saver' });
    await user.selectOptions(within(form).getByLabelText('Quality profile'), '7');
    await user.selectOptions(within(form).getByLabelText('Folder'), '/anime');
    await user.type(within(form).getByLabelText('More tags (with commas)'), 'anime');
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/settings/routing')).toEqual({
      name: 'Anime movies', on: true, server_id: 2, genres: [16], languages: ['ja'],
      keywords: [{ id: 210024, name: 'anime' }], user_ids: [], role_ids: [], quality_profile_id: 7,
      root_folder: '/anime', tags: ['anime'], series_type: null,
    }));
    expect(await within(card).findByText('1. Anime movies')).toBeInTheDocument();
    expect(within(card).getByText(/Genres: Animation · Language: Japanese · Keywords: anime/)).toBeInTheDocument();
    expect(within(card).getByText(/Goes to Radarr anime \(movies\) · Space saver · \/anime · Tags: anime/)).toBeInTheDocument();
    expect(screen.getByText('Saved.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('moves and removes rules', async () => {
    const second = { ...made, id: 10, name: 'Mom', genres: [], languages: [], keywords: [], user_ids: [7],
      quality_profile_id: null, quality_profile_name: null, root_folder: null, tags: [] };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: hd, servers: { radarr: [hd, anime], sonarr: [] } },
      'GET /api/settings/tmdb': { key_set: true },
      'GET /api/settings/routing': page([made, second]),
      'POST /api/settings/routing/10/move': page([second, made]),
      'DELETE /api/settings/routing/9': page([second]),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Where requests go' });
    expect(await within(card).findByText('Asked by: Mom')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Move Anime movies up' })).toBeDisabled();
    await user.click(within(card).getByRole('button', { name: 'Move Mom up' }));
    expect(bodyOf(fetchMock, 'POST', '/api/settings/routing/10/move')).toEqual({ by: -1 });
    expect(await within(card).findByText('1. Mom')).toBeInTheDocument();
    await user.click(within(card).getByRole('button', { name: 'Remove Anime movies' }));
    await user.click(within(screen.getByRole('alertdialog', { name: 'Remove the rule Anime movies?' })).getByRole('button', { name: 'Remove rule' }));
    await vi.waitFor(() => expect(within(card).queryByText(/Anime movies/)).not.toBeInTheDocument());
  });

  it('shows on a waiting request where it goes', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [{ ...pendingReq, editable: true }],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      [`GET /api/requests/${pendingReq.id}/edit`]: {
        id: pendingReq.id, kind: 'movie', title: 'The Matrix', seasons: null, episodes: null, quality_profile_id: null,
        root_folder: null, quality_profiles: [{ id: 7, name: 'Space saver' }], root_folders: ['/anime'],
        default_quality_profile_id: 7, default_root_folder: '/anime', server: 'Radarr anime', rule: 'Anime movies',
        tags: ['anime', '2-kid'],
      },
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Change The Matrix' }));
    expect(await screen.findByText('Goes to Radarr anime, by the rule Anime movies. Tags: anime, 2-kid')).toBeInTheDocument();
  });
});

describe('Asking for someone else, and picking where', () => {
  const RIGHTS_ALL = { approve: true, see_others: true, report: true, better: true, free: true, along: true, advanced: true };
  const matrixTitle = {
    kind: 'movie', tmdb_id: 603, title: 'The Matrix', original_title: null, year: 1999, tagline: null, overview: null,
    poster: null, backdrop: null, genres: [], rating: null, votes: 0, tmdb_status: 'Released', trailer: null, imdb_id: null,
    runtime: 136, certification: null, requestable: true, state: 'none', mine: false, joinable: false, cast: [], crew: [],
  };
  const where = (serverId) => ({
    servers: [{ id: 1, name: 'Radarr', default: true }, { id: 3, name: 'Radarr anime', default: false }],
    server_id: serverId,
    quality_profiles: serverId === 3 ? [{ id: 4, name: 'HD-1080p' }] : [{ id: 4, name: 'HD-1080p' }, { id: 7, name: 'Space saver' }],
    root_folders: serverId === 3 ? ['/anime'] : ['/movies'],
    default_quality_profile_id: 7, default_root_folder: serverId === 3 ? '/anime' : '/movies',
  });

  it('asks for a movie for someone else, on a picked server', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/title/movie/603': matrixTitle,
      'GET /api/requests/people': { people: [
        { id: 2, name: 'kid', kinds: ['movie', 'tv'], four_k: false },
        { id: 4, name: 'reader', kinds: ['book'], four_k: false },
      ] },
      'GET /api/requests/where?kind=movie': where(1),
      'GET /api/requests/where?kind=movie&server_id=3': where(3),
      'POST /api/requests': () => reply(201, { id: 9, title: 'The Matrix', status: 'approved', user: 'kid', made_by: 'Boss' }),
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    await fromMenu(user, 'The Matrix', 'Request options…');
    const options = screen.getByRole('group', { name: 'Request options' });
    const askFor = within(options).getByRole('combobox', { name: 'Ask for' });
    await within(options).findByRole('option', { name: 'kid' });
    expect(within(options).getByRole('option', { name: "reader (their role can't ask for this)" })).toBeDisabled();
    await user.selectOptions(askFor, '2');
    const server = await within(options).findByRole('combobox', { name: 'Server' });
    expect(within(options).getByRole('option', { name: 'Default: Space saver' })).toBeInTheDocument();
    await user.selectOptions(server, '3');
    await within(options).findByRole('option', { name: 'Default: /anime' });
    await user.selectOptions(within(options).getByRole('combobox', { name: 'Folder' }), '/anime');
    expect(within(options).getByText("A pick keeps it on Radarr anime: rules for where requests go don't move it.")).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request The Matrix' }));
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix is requested for kid and on its way.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'movie', tmdb_id: 603, for_user_id: 2, server_id: 3, root_folder: '/anime',
    });
  });

  const PEOPLE = { people: [
    { id: 2, name: 'kid', kinds: ['movie', 'tv', 'book', 'comic'], four_k: false },
    { id: 4, name: 'gamer', kinds: ['game'], four_k: false },
  ] };

  it('asks for a book for someone else, with no server to pick', async () => {
    const hyperion = {
      kind: 'book', title: 'Hyperion', author: 'Dan Simmons', authors: ['Dan Simmons'], year: 1989, series: null,
      provider: 'google_books', foreign_id: 'gb-1', poster: null, overview: null, state: 'none',
      formats: [{ format: 'ebook', state: 'none' }, { format: 'audiobook', state: 'none' }],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/book/google_books/gb-1': hyperion,
      'GET /api/requests/people': PEOPLE,
      'POST /api/requests': () => reply(201, { id: 9, title: 'Hyperion', status: 'approved', user: 'kid', made_by: 'Boss' }),
    });
    renderAt('/book/google_books/gb-1');
    const user = userEvent.setup();
    await fromMenu(user, 'Hyperion', 'Request options…');
    const options = screen.getByRole('group', { name: 'Request options' });
    await within(options).findByRole('option', { name: 'kid' });
    expect(within(options).getByRole('option', { name: "gamer (their role can't ask for this)" })).toBeDisabled();
    // Books have no Radarr or Sonarr to pick.
    expect(within(options).queryByRole('combobox', { name: 'Quality profile' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith('/api/requests/where'))).toBe(false);
    await user.selectOptions(within(options).getByRole('combobox', { name: 'Ask for' }), '2');
    await user.click(screen.getByRole('button', { name: 'Request Hyperion, both' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Hyperion is requested for kid and on its way.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'book', provider: 'google_books', foreign_id: 'gb-1', formats: ['ebook', 'audiobook'], for_user_id: 2,
    });
  });

  it('reports a problem with a book from the "…" menu, in one row with Request', async () => {
    const book = {
      kind: 'book', title: 'Hyperion', author: 'Dan Simmons', authors: ['Dan Simmons'], year: 1989, series: null,
      provider: 'google_books', foreign_id: 'gb-1', poster: null, overview: null, state: 'available',
      formats: [{ format: 'ebook', state: 'available' }, { format: 'audiobook', state: 'none' }],
    };
    mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/book/google_books/gb-1': book,
      'GET /api/problems/types': { types: [] },
    });
    renderAt('/book/google_books/gb-1');
    const user = userEvent.setup();
    const more = await screen.findByRole('button', { name: 'More for Hyperion' });
    // One row (DESIGN-RULES C2.5): the format choice, Request, then "…".
    expect(more.parentElement.parentElement).toBe(screen.getByRole('radio', { name: 'Ebook' }).closest('.flex-wrap'));
    await user.click(more);
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Request options…', 'Report a problem']);
    await user.click(screen.getByRole('menuitem', { name: 'Report a problem' }));
    const box = await screen.findByLabelText('Report a problem with Hyperion');
    await waitFor(() => expect(box).toHaveFocus());
    await user.click(within(box).getByRole('button', { name: 'Never mind' }));
    expect(screen.queryByLabelText('Report a problem with Hyperion')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'More for Hyperion' })).toHaveFocus();
  });

  it('forgets who it was for once the options go away', async () => {
    const book = (ebook, audiobook) => ({
      kind: 'book', title: 'Hyperion', author: 'Dan Simmons', authors: ['Dan Simmons'], year: 1989, series: null,
      provider: 'google_books', foreign_id: 'gb-1', poster: null, overview: null, state: 'none',
      formats: [{ format: 'ebook', state: ebook }, { format: 'audiobook', state: audiobook }],
    });
    let asked = 0;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/book/google_books/gb-1': () => reply(200, asked ? book('requested', 'none') : book('none', 'none')),
      'GET /api/requests/people': PEOPLE,
      'POST /api/requests': () => {
        asked += 1;
        return reply(201, { id: 8 + asked, title: 'Hyperion', status: 'approved', user: 'kid', made_by: 'Boss' });
      },
    });
    renderAt('/book/google_books/gb-1');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('radio', { name: 'Ebook' }));
    await fromMenu(user, 'Hyperion', 'Request options…');
    const options = screen.getByRole('group', { name: 'Request options' });
    await within(options).findByRole('option', { name: 'kid' });
    await user.selectOptions(within(options).getByRole('combobox', { name: 'Ask for' }), '2');
    await user.click(screen.getByRole('button', { name: 'Request Hyperion, ebook' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Hyperion is requested for kid and on its way.');
    // The ebook is requested, so the options went away. The audiobook is for me.
    await user.click(screen.getByRole('radio', { name: 'Audiobook' }));
    expect(screen.queryByRole('group', { name: 'Request options' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'More for Hyperion' }));
    expect(screen.getByRole('menuitem', { name: 'Request options…' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Request Hyperion, audiobook' }));
    await waitFor(() => expect(asked).toBe(2));
    const last = fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests' && i?.method === 'POST').at(-1);
    expect(JSON.parse(last[1].body)).toEqual({ kind: 'book', provider: 'google_books', foreign_id: 'gb-1', formats: ['audiobook'] });
  });

  const shelf = (id, title, extra = {}) => ({
    kind: 'book', title, author: 'Mira Holt', authors: ['Mira Holt'], year: 2015, provider: 'hardcover', foreign_id: id,
    poster: null, series: null, series_position: null, state: 'none',
    formats: [{ format: 'ebook', state: 'none', joinable: false, mine: false }, { format: 'audiobook', state: 'none', joinable: false, mine: false }],
    ...extra,
  });

  it("asks for all of an author's books for someone else", async () => {
    window.localStorage.clear();
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/author?name=Mira%20Holt': {
        name: 'Mira Holt', photo: null, bio: null, born_year: null, death_year: null, source: 'hardcover', series_known: true,
        total: 2, series: [], books: [shelf('lc-3', 'The Drowned Bell'), shelf('lc-4', 'Harbor of Glass')],
      },
      'GET /api/requests/people': PEOPLE,
      'POST /api/requests/books': () => reply(201, {
        requests: [{ id: 7, title: 'The Drowned Bell', status: 'approved' }, { id: 8, title: 'Harbor of Glass', status: 'approved' }],
        joined: 0, skipped: [], unknown: 0,
      }),
    });
    renderAt('/author?name=Mira%20Holt');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Request options…' }));
    const options = screen.getByRole('group', { name: 'Request options' });
    await within(options).findByRole('option', { name: 'kid' });
    expect(within(options).queryByRole('combobox', { name: 'Quality profile' })).not.toBeInTheDocument();
    await user.selectOptions(within(options).getByRole('combobox', { name: 'Ask for' }), '2');
    await user.click(screen.getByRole('button', { name: "Request all of Mira Holt's books (2)" }));
    await user.click(screen.getByRole('button', { name: 'Yes, request 2' }));
    expect(await screen.findByRole('status')).toHaveTextContent('2 books are requested for kid and on their way.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests/books')).toEqual({
      items: [{ provider: 'hardcover', foreign_id: 'lc-3' }, { provider: 'hardcover', foreign_id: 'lc-4' }],
      formats: ['ebook'], for_user_id: 2,
    });
  });

  it("asks for a series for someone else, past your own limit", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/series/7': {
        id: 7, name: 'Lantern Coast', author: 'Mira Holt', extras: [],
        books: [
          shelf('lc-3', 'The Drowned Bell', { place: 3, part: 'main', holds: null, out: true }),
          shelf('lc-4', 'Harbor of Glass', { place: 4, part: 'main', holds: null, out: true }),
        ],
        limit: { kind: 'book', limit: 1, used: 1, remaining: 0, days: 7, next_free_at: null },
      },
      'GET /api/requests/people': PEOPLE,
      'POST /api/requests/books': () => reply(201, {
        requests: [{ id: 7, title: 'The Drowned Bell', status: 'approved' }, { id: 8, title: 'Harbor of Glass', status: 'approved' }],
        joined: 1, skipped: ['Salt and Cinder'], unknown: 0,
      }),
    });
    renderAt('/series/7?as=ebook');
    const user = userEvent.setup();
    expect(await screen.findByText("You've used your 1 book for the last 7 days.")).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request selected (2)' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Request options…' }));
    const options = screen.getByRole('group', { name: 'Request options' });
    await within(options).findByRole('option', { name: 'kid' });
    await user.selectOptions(within(options).getByRole('combobox', { name: 'Ask for' }), '2');
    // Your own limit doesn't count for someone else.
    expect(screen.queryByText("You've used your 1 book for the last 7 days.")).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request selected (2)' }));
    expect(await screen.findByRole('status')).toHaveTextContent(
      '2 books are requested for kid and on their way. kid is on the list for 1 book someone else asked for. 1 was already on the server or theirs.',
    );
    expect(bodyOf(fetchMock, 'POST', '/api/requests/books')).toEqual({
      items: [{ provider: 'hardcover', foreign_id: 'lc-3' }, { provider: 'hardcover', foreign_id: 'lc-4' }],
      formats: ['ebook'], series: 7, for_user_id: 2,
    });
  });

  it('asks for a comic run for someone else; the issue cards stay your own', async () => {
    const issue = (id, number, extra = {}) => ({
      kind: 'comic', scope: 'issue', id, target: `4000-${id}`, number, name: null, title: `Saga #${number}`, poster: null,
      cover_date: null, year: 2012, volume: { id: 99, name: 'Saga' }, state: 'none', joinable: false, mine: false, ...extra,
    });
    const saga = {
      kind: 'comic', scope: 'run', id: 99, target: '4050-99', title: 'Saga', year: 2012, publisher: 'Image', poster: null,
      deck: null, description: null, site_url: null, issue_count: 2, have: 0, missing: 2, followed: false, state: 'none',
      joinable: false, mine: false, people: [], issues: [issue(1001, '1'), issue(1002, '2')],
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...boss, rights: RIGHTS_ALL }),
      'GET /api/comic/run/99': saga,
      'GET /api/requests/people': PEOPLE,
      'POST /api/requests': () => reply(201, { id: 9, title: 'Saga', status: 'approved', user: 'kid', made_by: 'Boss' }),
    });
    renderAt('/comic/run/99');
    const user = userEvent.setup();
    await fromMenu(user, 'Saga', 'Request options…');
    const options = screen.getByRole('group', { name: 'Request options' });
    await within(options).findByRole('option', { name: 'kid' });
    await user.selectOptions(within(options).getByRole('combobox', { name: 'Ask for' }), '2');
    await user.click(screen.getByRole('button', { name: 'Request run: Saga' }));
    await user.click(screen.getByRole('button', { name: 'Yes, request' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saga is requested for kid and on its way.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'comic', provider: 'comicvine', foreign_id: '4050-99', for_user_id: 2,
    });
    // An issue card's Request is a plain one, for you.
    await user.click(screen.getByRole('button', { name: 'Request: Saga #2' }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests' && i?.method === 'POST')).toHaveLength(2));
    const last = fetchMock.mock.calls.filter(([u, i]) => u === '/api/requests' && i?.method === 'POST').at(-1);
    expect(JSON.parse(last[1].body)).toEqual({ kind: 'comic', provider: 'comicvine', foreign_id: '4000-1002' });
  });

  it('shows no options to a plain profile, or with an older server', async () => {
    mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS_ALL, approve: false, see_others: false, advanced: false } }),
      'GET /api/title/movie/603': matrixTitle,
    });
    const { unmount } = renderAt('/title/movie/603');
    expect(await screen.findByRole('button', { name: 'Request The Matrix' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request options…' })).not.toBeInTheDocument();
    unmount();
    mockFetch({ 'GET /api/auth/status': status(boss), 'GET /api/title/movie/603': matrixTitle });
    renderAt('/title/movie/603');
    expect(await screen.findByRole('button', { name: 'Request The Matrix' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request options…' })).not.toBeInTheDocument();
  });

  it('a trusted role picks the profile, without Ask for', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status({ ...kid, rights: { ...RIGHTS_ALL, approve: false, see_others: false } }),
      'GET /api/title/movie/603': matrixTitle,
      'GET /api/requests/where?kind=movie': where(1),
      'POST /api/requests': () => reply(201, { id: 9, title: 'The Matrix', status: 'pending' }),
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    await fromMenu(user, 'The Matrix', 'Request options…');
    const options = screen.getByRole('group', { name: 'Request options' });
    await user.selectOptions(await within(options).findByRole('combobox', { name: 'Quality profile' }), '4');
    expect(within(options).queryByRole('combobox', { name: 'Ask for' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request The Matrix' }));
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 603, quality_profile_id: 4 });
  });

  it('says on a request who asked for it for you', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([{ ...pendingReq, status: 'approved', user: 'kid', made_by: 'Boss' }]),
    });
    renderAt('/requests');
    expect(await screen.findByText('Boss asked for it for you.')).toBeInTheDocument();
  });

  it('picks the server of a waiting request', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [{ ...pendingReq, editable: true }],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
      [`GET /api/requests/${pendingReq.id}/edit`]: {
        id: pendingReq.id, kind: 'movie', title: 'The Matrix', seasons: null, episodes: null, quality_profile_id: 7,
        root_folder: null, quality_profiles: [{ id: 7, name: 'Space saver' }], root_folders: ['/anime'],
        default_quality_profile_id: 7, default_root_folder: '/anime', server: 'Radarr anime', rule: 'Anime movies', tags: [],
        servers: [{ id: 1, name: 'Radarr' }, { id: 3, name: 'Radarr anime' }], server_id: null,
      },
      [`PATCH /api/requests/${pendingReq.id}`]: { ...pendingReq },
    });
    renderAt('/approvals');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Change The Matrix' }));
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Server' }), '1');
    expect(screen.getByText("Save, then press Change again to pick that server's profile and folder.")).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Quality profile' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(bodyOf(fetchMock, 'PATCH', `/api/requests/${pendingReq.id}`)).toEqual({
      server_id: 1, quality_profile_id: null, root_folder: null,
    }));
  });
});

describe('On a media server only', () => {
  it("offers no better copy for what only Plex has", async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': {
        kind: 'movie', tmdb_id: 603, title: 'The Matrix', original_title: null, year: 1999, tagline: null, overview: null,
        poster: null, backdrop: null, genres: [], rating: null, votes: 0, tmdb_status: 'Released', trailer: null, imdb_id: null,
        runtime: 136, certification: null, requestable: true, state: 'available', on_media_only: true, mine: false, joinable: false,
        cast: [], crew: [],
      },
    });
    renderAt('/title/movie/603');
    expect(await screen.findByText('On the server')).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'More for The Matrix' }));
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Report a problem']);
  });
});

describe('My alert apps', () => {
  const choices = [
    { event: 'request_approved', label: 'My request was approved' },
    { event: 'request_ready', label: 'My request is ready' },
  ];
  const prefs = (channels) => ({
    email: null, email_alerts: false, email_events: [], email_ready: false, push_devices: 0, browsers: 0,
    push_events: [], choices, channels,
    channel_kinds: [
      { kind: 'telegram', label: 'Telegram', help: 'Start a chat with @family_bot in Telegram and send it /start.' },
      { kind: 'pushover', label: 'Pushover', help: 'Your user key is at the top of pushover.net.', own_token: 'optional' },
      { kind: 'ntfy', label: 'ntfy', help: 'Pick a long, odd topic name.', server: 'https://ntfy.sh' },
    ],
  });
  const mine = {
    id: 9, kind: 'telegram', name: 'Telegram', label: 'Telegram', url_hint: 'ID …6789', secret_set: false,
    events: ['request_ready'], enabled: true, last_sent_at: null, last_ok: null, last_error: null,
  };

  it('adds Telegram with only an ID and tests it', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs([]),
      'POST /api/account/channels': () => reply(201, mine),
      'POST /api/account/channels/9/test': {
        ok: true, detail: 'Sent. Look in Telegram.', channel: { ...mine, last_sent_at: '2026-12-29T10:00:00Z', last_ok: true },
      },
    });
    renderAt('/account');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Add an alert app' }));
    const form = screen.getByRole('form', { name: 'Add an alert app' });
    expect(within(form).getByText(/@family_bot/)).toBeInTheDocument();
    expect(within(form).queryByLabelText(/token/i)).toBeNull();
    await user.type(within(form).getByLabelText('Your Telegram ID'), '123456789');
    await user.click(within(form).getByLabelText('My request was approved'));
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(bodyOf(fetchMock, 'POST', '/api/account/channels')).toEqual({
      kind: 'telegram', url: '123456789', events: ['request_ready'],
    });
    const list = await screen.findByRole('list', { name: 'My alert apps' });
    expect(within(list).getByText(/ID …6789/)).toBeInTheDocument();
    await user.click(within(list).getByRole('button', { name: 'Send Telegram a test' }));
    expect(await within(list).findByText('Sent. Look in Telegram.')).toBeInTheDocument();
  });

  it('asks for a Pushover token only as an extra', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': prefs([]),
    });
    renderAt('/account');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Add an alert app' }));
    const form = screen.getByRole('form', { name: 'Add an alert app' });
    await user.selectOptions(within(form).getByLabelText('App'), 'pushover');
    expect(within(form).getByLabelText(/Your application token \(optional: the server has one\)/)).toBeInTheDocument();
    await user.selectOptions(within(form).getByLabelText('App'), 'ntfy');
    expect(within(form).getByText('(on https://ntfy.sh)')).toBeInTheDocument();
  });

  it('is hidden when the server offers none', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/alerts': { ...prefs([]), channel_kinds: [] },
    });
    renderAt('/account');
    expect(await screen.findByText('Alerts in this browser')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'My alert apps' })).toBeNull();
  });

  it("lets admins set up people's alert apps without showing tokens", async () => {
    const personal = {
      on: true, telegram_set: false, telegram_name: null, pushover_set: false, ntfy_server: 'https://ntfy.sh',
      discord_ready: false,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': {
        targets: [], kinds: ['discord'], events: [{ event: 'request_ready', label: 'A request is ready' }],
        default_template: '{}', personal,
      },
      'PUT /api/settings/webhooks/personal': { ...personal, telegram_set: true, telegram_name: '@family_bot' },
    });
    renderAt('/settings/webhooks');
    const user = userEvent.setup();
    const form = await screen.findByRole('form', { name: "People's own alert apps" });
    expect(within(form).getByText('Discord mentions need a Discord channel above.')).toBeInTheDocument();
    await user.type(within(form).getByLabelText(/Telegram bot token/), '123456789:AAH-telegram-bot-token-0123456789abcdefgh');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/webhooks/personal')).toEqual({
      on: true, ntfy_server: 'https://ntfy.sh', telegram_token: '123456789:AAH-telegram-bot-token-0123456789abcdefgh',
    }));
    expect(await within(form).findByText('(saved: @family_bot)')).toBeInTheDocument();
    expect(within(form).getByLabelText(/Telegram bot token/)).toHaveValue('');
  });

  it("removes a saved bot token at once, keeping the page's other changes", async () => {
    const personal = {
      on: true, telegram_set: true, telegram_name: '@family_bot', pushover_set: false, ntfy_server: 'https://ntfy.sh',
      discord_ready: false,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/webhooks': {
        targets: [], kinds: ['discord'], events: [{ event: 'request_ready', label: 'A request is ready' }],
        default_template: '{}', personal,
      },
      'PUT /api/settings/webhooks/personal': (init) => reply(200, { ...personal, telegram_set: !('telegram_token' in JSON.parse(init.body)), telegram_name: null }),
    });
    renderAt('/settings/webhooks');
    const user = userEvent.setup();
    const form = await screen.findByRole('form', { name: "People's own alert apps" });
    const ntfy = within(form).getByLabelText(/ntfy server/);
    await user.clear(ntfy);
    await user.type(ntfy, 'https://ntfy.example.org');
    await user.click(within(form).getByRole('button', { name: 'Remove the bot' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/webhooks/personal')).toEqual({ telegram_token: '' }));
    expect(within(form).getByLabelText(/ntfy server/)).toHaveValue('https://ntfy.example.org');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
  });
});

describe('Language and country', () => {
  const movie = {
    kind: 'movie', tmdb_id: 603, title: 'Matrix', original_title: 'The Matrix', year: 1999, date: '1999-03-30',
    tagline: null, overview: 'Un hacker descubre cómo es el mundo de verdad.', poster: null, backdrop: null,
    genres: [], rating: null, votes: 0, tmdb_status: 'Released', trailer: null, imdb_id: null, runtime: 136,
    certification: 'R', requestable: true, state: 'none', mine: false, joinable: false, cast: [], crew: [],
  };

  it('shows where to watch in your country, crediting JustWatch', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': {
        ...movie,
        where_to_watch: {
          region: 'DE', link: 'https://www.themoviedb.org/movie/603-the-matrix/watch?locale=DE',
          stream: [{ id: 8, name: 'Netflix', logo: 'https://image.tmdb.org/t/p/w92/nf.jpg' }],
          free: [], ads: [], rent: [{ id: 2, name: 'Apple TV', logo: null }], buy: [],
        },
      },
    });
    renderAt('/title/movie/603');
    const region = await screen.findByRole('region', { name: 'Where to watch in Germany' });
    expect(within(region).getByText('Netflix')).toBeInTheDocument();
    expect(within(region).getByText('Rent')).toBeInTheDocument();
    expect(within(region).queryByText('Buy')).toBeNull();
    expect(within(region).getByText(/Streaming information from JustWatch/)).toBeInTheDocument();
    expect(within(region).getByRole('link', { name: 'All the ways to watch' }))
      .toHaveAttribute('href', 'https://www.themoviedb.org/movie/603-the-matrix/watch?locale=DE');
  });

  it('hides Where to watch when nothing is listed', async () => {
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/title/movie/603': { ...movie, where_to_watch: null },
    });
    renderAt('/title/movie/603');
    expect(await screen.findByRole('heading', { name: 'Matrix' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: /Where to watch/ })).toBeNull();
  });

  it('lets each person pick their own, or follow the server', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/account/place': {
        language: null, region: null, server: { language: 'en-US', region: 'US' },
        languages: ['en-US', 'es-ES', 'de-DE'], regions: ['US', 'DE', 'ES'],
      },
      'PUT /api/account/place': { ...kid, language: 'es-ES', region: 'ES' },
    });
    renderAt('/account');
    const user = userEvent.setup();
    const form = await screen.findByRole('form', { name: 'Language and country' });
    expect(within(form).getByLabelText('Language')).toHaveDisplayValue("The server's: American English");
    await user.selectOptions(within(form).getByLabelText('Language'), 'es-ES');
    await user.selectOptions(within(form).getByLabelText('Country'), 'Spain');
    await user.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await within(form).findByRole('status')).toHaveTextContent('Saved.');
    expect(bodyOf(fetchMock, 'PUT', '/api/account/place')).toEqual({ language: 'es-ES', region: 'ES' });
  });

  it("sets the server's for everyone else", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: true, language: 'en-US', region: 'US', languages: ['en-US', 'fr-CA'], regions: ['US', 'CA'] },
      'GET /api/settings/photos': { badges: true },
      'PUT /api/settings/tmdb/place': { key_set: true, language: 'fr-CA', region: 'CA' },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const form = await screen.findByRole('form', { name: 'Language and country' });
    await user.selectOptions(within(form).getByLabelText('Language'), 'fr-CA');
    await user.selectOptions(within(form).getByLabelText('Country'), 'CA');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await within(form).findByRole('status')).toHaveTextContent('Everyone who hasn');
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/tmdb/place')).toEqual({ language: 'fr-CA', region: 'CA' });
  });
});

describe('Music', () => {
  const LONG = { timeout: 3000 };
  const ARTIST = 'a74b1b7f-71a5-4011-9441-d0b5e4122711';
  const KEEPERS = '1b022e01-4da6-387b-8658-8678046e4cef';
  const OLD_LIGHT = '2c133f12-5eb7-498c-9769-9789157f5d0f';
  const BELL = '3d244023-6fc8-4a9d-a87a-a89a268a6e10';
  const album = (id, title, extra = {}) => ({
    kind: 'music', scope: 'album', provider: 'musicbrainz', foreign_id: id, title, artist: 'The Lanterns', artist_id: ARTIST,
    year: 2019, date: '2019-05-01', type: 'Album', secondary: [], group: 'album', poster: null, tracks_have: 0,
    tracks_total: 10, state: 'none', in_lidarr: false, mine: false, joinable: false, ...extra,
  });
  const lanterns = {
    kind: 'music', scope: 'artist', foreign_id: ARTIST, title: 'The Lanterns', disambiguation: 'folk band from Leeds',
    type: 'Group', overview: 'A folk band.', genres: ['folk', 'indie'], poster: null, in_lidarr: false,
  };

  it('finds artists and albums, and asks for an album', async () => {
    let looks = 0;
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      'GET /api/searches': [],
      'GET /api/search?kind=music&q=lantern&keep=false': () => {
        looks += 1;
        return reply(200, [
          lanterns,
          album(KEEPERS, 'Keepers', looks > 1 ? { mine: true } : {}),
          album(OLD_LIGHT, 'Old Light', { state: 'partial', tracks_have: 3, tracks_total: 10, year: 2015 }),
          album(BELL, 'The Drowned Bell', { state: 'available', tracks_have: 9, tracks_total: 9, year: 2021 }),
        ]);
      },
      'POST /api/searches': () => reply(204),
      'POST /api/requests': () => reply(201, { id: 5, kind: 'music', title: 'Keepers', status: 'pending' }),
    });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Music']);
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Find an artist or album');
    const user = userEvent.setup();
    await user.type(screen.getByLabelText('Search'), 'lantern');
    const open = await screen.findByRole('link', { name: 'See the albums of The Lanterns' }, LONG);
    expect(open).toHaveAttribute('href', `/music/artist/${ARTIST}`);
    expect(screen.getByText('folk band from Leeds · folk, indie')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Keepers' })).toHaveAttribute('href', `/music/album/${KEEPERS}`);
    expect(screen.getByText('by The Lanterns · 2019 · Album')).toBeInTheDocument();
    // Some tracks here: it can still be asked for, for the rest.
    expect(screen.getByText('by The Lanterns · 2015 · Album · 3 of 10 tracks')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request Old Light' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request The Drowned Bell' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Request Keepers' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Keepers is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'music', foreign_id: KEEPERS });
    // Asked: it comes back as yours.
    await vi.waitFor(() => expect(screen.queryByRole('button', { name: 'Request Keepers' })).toBeNull());
  });

  const page = (extra = {}) => ({
    ...lanterns,
    groups: [
      { type: 'album', albums: [album(KEEPERS, 'Keepers'), album(OLD_LIGHT, 'Old Light', { state: 'available', tracks_have: 10 })] },
      { type: 'ep', albums: [album(BELL, 'The Drowned Bell', { type: 'EP', group: 'ep', joinable: true })] },
    ],
    album_count: 3, missing: 2, note: null, source: 'musicbrainz', ...extra,
  });

  it("asks for all of an artist's albums, and new ones too", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/artist/${ARTIST}`]: page(),
      'POST /api/requests/music': () =>
        reply(201, { requests: [{ id: 8, kind: 'music', title: 'Keepers', status: 'pending' }], joined: 1, skipped: ['Old Light'] }),
    });
    renderAt(`/music/artist/${ARTIST}`);
    expect(await screen.findByRole('heading', { name: 'The Lanterns' })).toBeInTheDocument();
    expect(screen.getByText('3 albums · 2 not on the server')).toBeInTheDocument();
    expect(screen.getByText('Albums come from MusicBrainz.')).toBeInTheDocument();
    const albums = screen.getByRole('region', { name: 'Albums' });
    expect(within(albums).getByText('On the server')).toBeInTheDocument();
    const eps = screen.getByRole('region', { name: 'EPs' });
    expect(within(eps).getByRole('button', { name: 'Notify me about The Drowned Bell' })).toBeInTheDocument();
    const user = userEvent.setup();
    // One row of actions: Request all, Select, MusicBrainz and the "…" menu.
    expect(screen.getByRole('link', { name: 'The Lanterns on MusicBrainz' })).toHaveAttribute('href', `https://musicbrainz.org/artist/${ARTIST}`);
    // Request all asks first, starting on All albums. It counts the one
    // missing and the one someone else asked for (joined).
    const all = screen.getByRole('button', { name: 'Request all (2)' });
    await user.click(all);
    expect(screen.getByText('Request 2 albums by The Lanterns?')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'All albums' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'All albums' })).toHaveFocus();
    await user.click(screen.getByRole('radio', { name: 'All albums and new ones' }));
    expect(screen.getByText('Request 2 albums by The Lanterns, and new ones as they come out?')).toBeInTheDocument();
    // Esc backs out, back to Request all; nothing is asked.
    await user.keyboard('{Escape}');
    expect(screen.queryByText('Request 2 albums by The Lanterns, and new ones as they come out?')).toBeNull();
    await vi.waitFor(() => expect(all).toHaveFocus());
    await user.click(all);
    await user.click(screen.getByRole('button', { name: 'Yes, request 2' }));
    // How it went: a toast.
    expect(await within(screen.getByTestId('toasts-done')).findByText(
      "Keepers requested. It waits for approval. You're on the list for 1 album someone else asked for. 1 was already on the server or yours.",
    )).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/music')).toEqual({ artist_id: ARTIST, new_albums: true });
  });

  it("ticks some of an artist's albums and asks for just those", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/artist/${ARTIST}`]: page({ source: 'lidarr', in_lidarr: true }),
      'POST /api/requests/music': () =>
        reply(201, { requests: [{ id: 9, kind: 'music', title: 'Keepers', status: 'approved' }], joined: 0, skipped: [] }),
    });
    renderAt(`/music/artist/${ARTIST}`);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Select' }));
    // Focus goes to the first album that can be ticked.
    await vi.waitFor(() => expect(screen.getByLabelText('Select Keepers')).toHaveFocus());
    expect(screen.queryByText('Albums come from MusicBrainz.')).toBeNull();
    // Only albums nobody asked for can be ticked.
    expect(screen.getByLabelText('Select The Drowned Bell')).toBeDisabled();
    await user.click(screen.getByLabelText('Select Keepers'));
    expect(screen.getByText('1 album selected')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request selected (1)' }));
    expect(await within(screen.getByTestId('toasts-done')).findByText('Keepers requested and on the way.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests/music')).toEqual({ artist_id: ARTIST, albums: [KEEPERS], new_albums: false });
  });

  it("shows an album's tracks by disc, with what's on the server, and asks for it", async () => {
    const track = (disc, number, title, length, here = false) => ({ disc, number, title, length, here });
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status({ ...kid, rights: { report: false } }), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: {
        ...album(KEEPERS, 'Keepers', { state: 'partial', tracks_have: 2, tracks_total: 3, in_lidarr: true, secondary: ['Live'] }),
        overview: null, note: null, source: 'lidarr', badge: null,
        tracks: [track(1, 1, 'Harbour', 187, true), track(1, 2, 'Lamplight', 245, true), track(2, 1, 'Tide Song', 3725)],
      },
      'POST /api/requests': () => reply(201, { id: 6, kind: 'music', title: 'Keepers', status: 'approved' }),
    });
    renderAt(`/music/album/${KEEPERS}`);
    expect(await screen.findByRole('heading', { name: 'Keepers' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'The Lanterns' })).toHaveAttribute('href', `/music/artist/${ARTIST}`);
    expect(screen.getByText('2019 · Album · Live · 3 tracks · 1:09:17')).toBeInTheDocument();
    expect(screen.getByText('2 of 3 tracks')).toBeInTheDocument();
    const one = screen.getByRole('region', { name: 'Disc 1' });
    expect(within(one).getByText('3:07')).toBeInTheDocument();
    expect(within(one).getAllByRole('img', { name: 'On the server' })).toHaveLength(2);
    const two = screen.getByRole('region', { name: 'Disc 2' });
    expect(within(two).getByText('1:02:05')).toBeInTheDocument();
    expect(within(two).queryByRole('img', { name: 'On the server' })).toBeNull();
    // One row: Request, MusicBrainz, and no "…" menu (nothing else for this profile).
    expect(screen.getByRole('link', { name: 'Keepers on MusicBrainz' })).toHaveAttribute('href', `https://musicbrainz.org/release-group/${KEEPERS}`);
    expect(screen.queryByRole('button', { name: 'More for Keepers' })).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Request Keepers' }));
    expect(await within(screen.getByTestId('toasts-done')).findByText('Keepers is requested and on its way.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'music', foreign_id: KEEPERS });
  });

  it('says which media server has an album, with a link that plays it there', async () => {
    const play = { on: 'plex', name: 'Plex', verb: 'play', url: 'https://app.plex.tv/desktop/#!/server/srv/details?key=%2Flibrary%2Fmetadata%2F501' };
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: {
        ...album(KEEPERS, 'Keepers', { state: 'available', on: 'Plex', play }),
        overview: null, note: null, source: 'musicbrainz', badge: null, tracks: [],
      },
    });
    renderAt(`/music/album/${KEEPERS}`);
    expect(await screen.findByRole('heading', { name: 'Keepers' })).toBeInTheDocument();
    // The line under the title, and where Request would be.
    expect(screen.getAllByText('On Plex')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Request Keepers' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Play on Plex: Keepers' })).toHaveAttribute('href', play.url);
  });

  it('reports a problem with an album on the server, from the "…" menu', async () => {
    const musicTypes = [
      reason('play', "Won't play or open", { music: "Won't play, or stops partway" }),
      reason('wrong', 'Wrong file', { music: 'Wrong album' }),
      reason('tracks', 'Missing tracks', { music: 'Missing tracks' }),
      reason('other', 'Something else', { music: 'Something else' }, true),
    ];
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: {
        ...album(KEEPERS, 'Keepers', { state: 'partial', tracks_have: 7, tracks_total: 10, in_lidarr: true }),
        overview: null, note: null, source: 'lidarr', badge: null, tracks: [],
      },
      'GET /api/problems/types': musicTypes,
      'POST /api/problems': () => reply(201, { id: 12, status: 'open' }),
    });
    renderAt(`/music/album/${KEEPERS}`);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'More for Keepers' }));
    await user.click(screen.getByRole('menuitem', { name: 'Report a problem' }));
    const reasons = await screen.findByRole('group', { name: "What's wrong with Keepers?" });
    expect(within(reasons).getAllByRole('radio').map((r) => r.closest('label').textContent)).toEqual([
      "Won't play, or stops partway", 'Wrong album', 'Missing tracks', 'Other: type your own',
    ]);
    // An album has no "when does it happen" time.
    expect(screen.queryByLabelText(/When does it happen/)).toBeNull();
    await user.click(within(reasons).getByLabelText('Missing tracks'));
    await user.click(screen.getByRole('button', { name: 'Send report' }));
    expect(await within(screen.getByTestId('toasts-done')).findByText('Thanks. An admin will look at it.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/problems')).toEqual({
      kind: 'music', provider: 'musicbrainz', foreign_id: KEEPERS, type: 'tracks', note: null,
    });
    expect(screen.queryByRole('group', { name: "What's wrong with Keepers?" })).toBeNull();
    await vi.waitFor(() => expect(screen.getByRole('button', { name: 'More for Keepers' })).toHaveFocus());
  });

  it("doesn't offer a report for an album that's only on a media server", async () => {
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: {
        ...album(KEEPERS, 'Keepers', { state: 'available', on: 'Plex' }),
        overview: null, note: null, source: 'musicbrainz', badge: null, tracks: [],
      },
    });
    renderAt(`/music/album/${KEEPERS}`);
    expect(await screen.findByRole('heading', { name: 'Keepers' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'More for Keepers' })).toBeNull();
  });

  it('lets admins search again for the missing tracks of an album', async () => {
    const tracks = {
      id: 14, kind: 'music', title: 'Keepers', author: 'The Lanterns', year: 2019, poster: null, type: 'tracks',
      type_label: 'Missing tracks', note: null, answer: null, status: 'open', status_label: 'Open', user_id: 2,
      user: 'kid', resolved_by: null, created_at: '2026-12-10T18:00:00+00:00', resolved_at: null, at_time: null,
      season: null, episode: null, where: null, fix: null, fix_at: null, fix_detail: null,
      can_fix: { replace: true, search: true, why: null },
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': [tracks],
      'GET /api/problems/14/files': { files: [], missing_only: true },
      'POST /api/problems/14/search': () => reply(200, { ...tracks, fix: 'search', status: 'working' }),
    });
    renderAt('/problems');
    const user = userEvent.setup();
    const row = (await screen.findByText('Keepers by The Lanterns (2019)')).closest('li');
    expect(within(row).getByText(/Album · Missing tracks/)).toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Search again' }));
    expect(await within(row).findByRole('group', { name: 'Are you sure?' })).toHaveTextContent(
      'Search for the missing tracks of Keepers?',
    );
    await user.click(within(row).getByRole('button', { name: 'Yes, search' }));
    await vi.waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/problems/14/search' && i.method === 'POST')).toBe(true));
  });

  it("lists Lidarr's other copies of an album, and says which is a whole discography", async () => {
    const bad = {
      id: 15, kind: 'music', title: 'Keepers', author: 'The Lanterns', year: 2019, poster: null, type: 'quality',
      type_label: 'Bad quality', note: null, answer: null, status: 'open', status_label: 'Open', user_id: 2,
      user: 'kid', resolved_by: null, created_at: '2026-12-10T18:00:00+00:00', resolved_at: null, at_time: null,
      season: null, episode: null, where: null, fix: null, fix_at: null, fix_detail: null,
      can_fix: { replace: true, search: true, why: null },
    };
    const copy = (guid, title, extra = {}) => ({
      guid, indexer_id: 3, indexer: 'Tracker', title, quality: 'FLAC', size: 300_000_000, languages: [], seeders: 9,
      leechers: 1, protocol: 'torrent', age_days: 2, full_season: false, discography: false, rejected: false, rejections: [], ...extra,
    });
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/problems?status=open': [bad],
      'GET /api/problems/15/files': { files: ['01 - Harbour.mp3'], missing_only: false },
      'GET /api/problems/15/releases': [
        copy('g-1', 'The.Lanterns.Keepers.FLAC'),
        copy('g-2', 'The.Lanterns.Discography.FLAC', { discography: true, rejected: true, rejections: ['Not wanted in profile'] }),
      ],
    });
    renderAt('/problems');
    const user = userEvent.setup();
    const row = (await screen.findByText('Keepers by The Lanterns (2019)')).closest('li');
    await user.click(within(row).getByRole('button', { name: 'Pick a replacement' }));
    const list = await screen.findByRole('list', { name: 'Copies of Keepers' });
    expect(within(list).getByText(/· Whole discography$/)).toBeInTheDocument();
    expect(within(list).getByText('Lidarr would skip it: Not wanted in profile')).toBeInTheDocument();
  });

  const RIGHTS = { approve: true, see_others: true, report: true, better: true, free: true, along: true, advanced: true };
  const keepersPage = { ...album(KEEPERS, 'Keepers'), overview: null, note: null, source: 'lidarr', badge: null, tracks: [] };

  it('opens Request options from the "…" menu, and closes the menu with Esc', async () => {
    mockFetch({
      'GET /api/auth/status': { ...status({ ...boss, rights: RIGHTS }), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: keepersPage,
      'GET /api/requests/people': { people: [{ id: 2, name: 'kid', kinds: ['music'] }] },
      'GET /api/requests/where?kind=music': {
        servers: [{ id: 1, name: 'Lidarr' }], server_id: 1, quality_profiles: [], root_folders: [],
        default_quality_profile_id: null, default_root_folder: null,
      },
    });
    renderAt(`/music/album/${KEEPERS}`);
    const user = userEvent.setup();
    const more = await screen.findByRole('button', { name: 'More for Keepers' });
    expect(screen.queryByRole('button', { name: 'Request options…' })).toBeNull();
    await user.click(more);
    expect(more).toHaveAttribute('aria-expanded', 'true');
    const item = screen.getByRole('menuitem', { name: 'Request options…' });
    expect(item).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(more).toHaveFocus();
    await user.click(more);
    await user.click(screen.getByRole('menuitem', { name: 'Request options…' }));
    const box = await screen.findByRole('group', { name: 'Request options' });
    // Focus goes into the box; Esc closes it and goes back to the menu.
    await vi.waitFor(() => expect(box).toHaveFocus());
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('group', { name: 'Request options' })).toBeNull();
    await vi.waitFor(() => expect(more).toHaveFocus());
    // From the menu, it opens and hides again.
    await user.click(more);
    await user.click(screen.getByRole('menuitem', { name: 'Request options…' }));
    expect(await screen.findByRole('group', { name: 'Request options' })).toBeInTheDocument();
    await user.click(more);
    await user.click(screen.getByRole('menuitem', { name: 'Hide request options' }));
    expect(screen.queryByRole('group', { name: 'Request options' })).toBeNull();
  });

  it("says in an error toast when a request was saved but Lidarr didn't take it", async () => {
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: keepersPage,
      'POST /api/requests': () => reply(201, { id: 6, kind: 'music', title: 'Keepers', status: 'failed', error: 'Lidarr is down' }),
    });
    renderAt(`/music/album/${KEEPERS}`);
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Request Keepers' }));
    const failed = screen.getByTestId('toasts-failed');
    expect(await within(failed).findByText(/Keepers/)).toBeInTheDocument();
    expect(within(screen.getByTestId('toasts-done')).queryByText(/Keepers/)).toBeNull();
  });

  it('keeps errors when newer done toasts push out older ones', async () => {
    function Buttons() {
      const toast = useToast();
      return (
        <>
          <button type="button" onClick={() => toast.failed('It broke')}>Break</button>
          <button type="button" onClick={() => toast.done(`Done ${Math.random()}`)}>Done</button>
        </>
      );
    }
    render(<Toasts><Buttons /></Toasts>);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Break' }));
    for (let i = 0; i < 4; i += 1) await user.click(screen.getByRole('button', { name: 'Done' }));
    expect(within(screen.getByTestId('toasts-failed')).getByText('It broke')).toBeInTheDocument();
    expect(within(screen.getByTestId('toasts-done')).getAllByText(/Done/)).toHaveLength(3);
  });

  it('shows placeholders while loading, then a problem card with Try again', async () => {
    let calls = 0;
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: () => {
        calls += 1;
        return calls === 1 ? reply(502, { detail: "Lidarr didn't answer. Check that it's running." }) : reply(200, keepersPage);
      },
    });
    renderAt(`/music/album/${KEEPERS}`);
    expect(await screen.findByRole('heading', { name: "Couldn't load this album" })).toBeInTheDocument();
    expect(screen.getByText("Lidarr didn't answer. Check that it's running.")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Show details' }));
    expect(screen.getByText(`HTTP 502 · /api/music/album/${KEEPERS}`)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'Keepers' })).toBeInTheDocument();
  });

  it('says where to connect Lidarr when music is not set up, and when a profile cannot open it', async () => {
    mockFetch({ 'GET /api/auth/status': { ...status(boss), kinds: ['movie'] } });
    const { unmount } = renderAt(`/music/artist/${ARTIST}`);
    expect(await screen.findByRole('heading', { name: 'Music needs Lidarr' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Connect Lidarr' })).toHaveAttribute('href', '/settings/connections#lidarr');
    unmount();
    mockFetch({ 'GET /api/auth/status': { ...status(kid), kinds: ['movie'] } });
    const second = renderAt(`/music/album/${KEEPERS}`);
    expect(await screen.findByText('An admin connects Lidarr first.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Connect Lidarr' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Go home' })).toHaveAttribute('href', '/');
    second.unmount();
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/album/${KEEPERS}`]: () => reply(403, { detail: "Your account can't ask for music." }),
    });
    renderAt(`/music/album/${KEEPERS}`);
    expect(await screen.findByRole('heading', { name: "You can't open this page" })).toBeInTheDocument();
    expect(screen.getByText("Your account can't ask for music.")).toBeInTheDocument();
  });

  it('keeps a failed request in a toast until it is closed', async () => {
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/artist/${ARTIST}`]: page(),
      'POST /api/requests': () => reply(429, { detail: "You've reached your Music limit." }),
    });
    renderAt(`/music/artist/${ARTIST}`);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Request Keepers' }));
    const failed = screen.getByTestId('toasts-failed');
    expect(await within(failed).findByText("You've reached your Music limit.")).toBeInTheDocument();
    await user.click(within(failed).getByRole('button', { name: 'Close' }));
    expect(within(failed).queryByText("You've reached your Music limit.")).toBeNull();
  });

  it('says so when nothing is missing, with Show all', async () => {
    const here = album(OLD_LIGHT, 'Old Light', { state: 'available', tracks_have: 10 });
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['music'] },
      [`GET /api/music/artist/${ARTIST}`]: page({ groups: [{ type: 'album', albums: [here] }], album_count: 1, missing: 0 }),
    });
    renderAt(`/music/artist/${ARTIST}`);
    const user = userEvent.setup();
    // Nothing to ask for: no Request all or Select.
    expect(await screen.findByRole('heading', { name: 'The Lanterns' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request all/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Select' })).toBeNull();
    await user.click(screen.getByRole('switch', { name: 'Only missing' }));
    expect(screen.getByText('Everything by The Lanterns is on the server or requested.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Albums' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(screen.getByRole('region', { name: 'Albums' })).toBeInTheDocument();
  });

  it('reports a problem with an album on My requests', async () => {
    const music = { ...pendingReq, id: 9, kind: 'music', title: 'Keepers', status: 'available', available_at: '2026-12-29T20:00:00+00:00' };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(kid),
      [MINE]: minePage([music]),
      'GET /api/problems/types': [reason('wrong', 'Wrong file', { music: 'Wrong album' }), reason('other', 'Something else', { music: 'Something else' }, true)],
      'POST /api/problems': () => reply(201, { id: 13, status: 'open' }),
    });
    renderAt('/requests');
    const user = userEvent.setup();
    const row = (await screen.findByText(/Keepers/)).closest('li');
    await user.click(within(row).getByRole('button', { name: 'Report a problem' }));
    const reasons = await within(row).findByRole('group', { name: "What's wrong with Keepers?" });
    await user.click(within(reasons).getByLabelText('Wrong album'));
    await user.click(within(row).getByRole('button', { name: 'Send report' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Thanks. An admin will look at it.');
    expect(bodyOf(fetchMock, 'POST', '/api/problems')).toEqual({ request_id: 9, type: 'wrong', note: null });
  });

  it('connects Lidarr with a metadata profile, and turns MusicBrainz and ListenBrainz off', async () => {
    const listenBrainz = {
      on: true,
      list: { at: new Date(Date.now() - 3 * 3600_000).toISOString(), albums: 100, shown: true },
      problem: { what: 'browser_check', at: new Date().toISOString(), again_at: new Date(Date.now() + 6 * 3600_000).toISOString() },
    };
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { lidarr: none },
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'POST /api/settings/services/lidarr/test': {
        version: '2.9.6',
        root_folders: [{ path: '/music', free_space: 1 }],
        quality_profiles: [{ id: 4, name: 'Lossless' }],
        metadata_profiles: [{ id: 1, name: 'Standard' }, { id: 2, name: 'Albums only' }],
      },
      'PUT /api/settings/services/lidarr': {
        url: 'http://192.168.1.10:8686', root_folder: '/music', quality_profile_id: 4, quality_profile_name: 'Lossless',
        metadata_profile_id: 2, metadata_profile_name: 'Albums only', tags: [], tag_requester: false, api_key_set: true, ready: true,
      },
      'GET /api/settings/musicbrainz': { on: true },
      'PUT /api/settings/musicbrainz': (init) => reply(200, JSON.parse(init.body)),
      'GET /api/settings/listenbrainz': listenBrainz,
      // Saving answers as reading does: the whole card.
      'PUT /api/settings/listenbrainz': (init) => reply(200, { ...listenBrainz, on: JSON.parse(init.body).on }),
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    expect(await screen.findByText(/Requested albums go to Lidarr. Its API key is under Settings, General in Lidarr./)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Set up Lidarr' }));
    await user.type(screen.getByLabelText('Lidarr address'), 'http://192.168.1.10:8686');
    await user.type(screen.getByLabelText('Lidarr API key'), 'pasted-key');
    await user.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByText('Connected to Lidarr 2.9.6.')).toBeInTheDocument();
    expect(screen.getByLabelText('Lidarr metadata profile')).toHaveValue('1');
    await user.selectOptions(screen.getByLabelText('Lidarr metadata profile'), '2');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/lidarr')).toEqual({
      url: 'http://192.168.1.10:8686', api_key: 'pasted-key', root_folder: '/music', quality_profile_id: 4,
      metadata_profile_id: 2, tags: [], tag_requester: false,
    });
    expect(screen.getByText('Albums only')).toBeInTheDocument();
    // Another Lidarr can be added, but not a 4K one.
    expect(screen.getByRole('button', { name: 'Add another Lidarr' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add a 4K Lidarr' })).toBeNull();
    const lookUp = await screen.findByRole('switch', { name: 'Look up artists and albums on MusicBrainz' });
    expect(lookUp).toBeChecked();
    await user.click(lookUp);
    expect(await screen.findByText(/Off: an artist's page lists only what Lidarr's album search finds/)).toBeInTheDocument();
    // Popular albums from ListenBrainz have their own switch, and what came of the last ask.
    const popular = await screen.findByRole('switch', { name: 'Show popular albums from ListenBrainz' });
    expect(popular).toBeChecked();
    expect(screen.getByText('Last list: 3 hours ago, 100 albums.')).toBeInTheDocument();
    expect(screen.getByText(/^ListenBrainz asked for a browser check, so there's no new list this time\. Requestarr asks again after /)).toBeInTheDocument();
    await user.click(popular);
    expect(screen.getByText("Off: ListenBrainz is never asked, and Discover's Music tab has no Popular albums.")).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/musicbrainz')).toEqual({ on: false }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'PUT', '/api/settings/listenbrainz')).toEqual({ on: false }));
    // Back on: the card still shows the last list and why there's no newer one.
    await user.click(await screen.findByRole('switch', { name: 'Show popular albums from ListenBrainz' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    const saves = () => fetchMock.mock.calls.filter(([u, i]) => u === '/api/settings/listenbrainz' && i?.method === 'PUT');
    await vi.waitFor(() => expect(saves().map(([, i]) => JSON.parse(i.body))).toEqual([{ on: false }, { on: true }]));
    expect(await screen.findByText('Last list: 3 hours ago, 100 albums.')).toBeInTheDocument();
    expect(screen.getByText(/^ListenBrainz asked for a browser check, so there's no new list this time\./)).toBeInTheDocument();
  });

  it("shows an artist's albums asked for together as one row in Approvals", async () => {
    const asked = (id, title) => ({
      id, kind: 'music', title, author: 'The Lanterns', provider: 'musicbrainz', foreign_id: id === 1 ? KEEPERS : OLD_LIGHT,
      status: 'pending', user: 'kid', error: null, batch: 'def456def456', batch_label: '2 albums by The Lanterns',
      created_at: '2026-12-29T10:00:00Z', formats: [],
    });
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [asked(1, 'Keepers'), asked(2, 'Old Light')],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?limit=50': [],
    });
    renderAt('/approvals');
    expect(await screen.findByText('2 albums by The Lanterns')).toBeInTheDocument();
    expect(screen.getByText('2 albums')).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show the albums' }));
    expect(screen.getByRole('link', { name: 'Keepers by The Lanterns' })).toHaveAttribute('href', `/music/album/${KEEPERS}`);
    expect(screen.getByRole('button', { name: 'Hide the albums' })).toBeInTheDocument();
  });
});

describe('A page that breaks', () => {
  function Broken() {
    throw new Error('Cannot read properties of undefined');
  }

  it("shows the app's own page with Reload and Go home, never a stack", async () => {
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const router = createMemoryRouter([{ path: '*', element: <Broken />, errorElement: <Crashed /> }]);
      render(<RouterProvider router={router} />);
      expect(await screen.findByRole('heading', { level: 1, name: 'Something went wrong' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Go home' })).toHaveAttribute('href', '/');
      expect(screen.queryByText(/Cannot read properties/)).not.toBeInTheDocument();
      expect(screen.queryByText(/at Broken/)).not.toBeInTheDocument();
      await userEvent.setup().click(screen.getByRole('button', { name: 'Show details' }));
      expect(screen.getByText('Cannot read properties of undefined')).toBeInTheDocument();
      expect(screen.queryByText(/Unexpected Application Error/)).not.toBeInTheDocument();
    } finally {
      quiet.mockRestore();
    }
  });
});

describe('Manga', () => {
  const LONG = { timeout: 3000 };
  const series = (id, title, extra = {}) => ({
    kind: 'manga', provider: 'anilist', foreign_id: id, title, year: 2015, poster: null, author: 'Mira Sato',
    authors: ['Mira Sato'], overview: 'A quiet story.', volumes: 3, status_word: 'FINISHED', have: 0,
    in_bindarr: false, requested: false, state: 'none', ...extra,
  });

  it('finds a manga series and asks for it', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['manga'] },
      'GET /api/searches': [],
      'GET /api/search?kind=manga&q=harbor&keep=false': [
        series('101', 'Harbor Lights'),
        series('102', 'Harbor Ferry', { state: 'requested', in_bindarr: true, have: 1, volumes: 4 }),
      ],
      'POST /api/searches': () => reply(204),
      'POST /api/requests': () => reply(201, { id: 5, kind: 'manga', title: 'Harbor Lights', status: 'pending' }),
    });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Manga']);
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Find a manga series');
    const user = userEvent.setup();
    await user.type(screen.getByLabelText('Search'), 'harbor');
    expect(await screen.findByText('by Mira Sato · 2015 · 3 volumes', {}, LONG)).toBeInTheDocument();
    // Partly on the server: how much, and no button (it's Bindarr's already).
    expect(screen.getByText('by Mira Sato · 2015 · 4 volumes · 1 on the server')).toBeInTheDocument();
    const ferry = screen.getByRole('heading', { name: 'Harbor Ferry' }).closest('li');
    expect(within(ferry).queryByRole('button', { name: 'Request' })).toBeNull();
    expect(within(ferry).getByText('Requested')).toBeInTheDocument();
    const lights = screen.getByRole('heading', { name: 'Harbor Lights' }).closest('li');
    expect(within(lights).getByRole('img', { name: 'Manga' })).toBeInTheDocument();
    await user.click(within(lights).getByRole('button', { name: 'Request' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Harbor Lights is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'manga', provider: 'anilist', foreign_id: '101' });
  });

  it("says when Bindarr can't ask for manga yet", async () => {
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['manga'] },
      'GET /api/searches': [],
      'GET /api/search?kind=manga&q=harbor&keep=false': () => reply(502, { detail: "Manga can't be asked for yet." }),
      'POST /api/searches': () => reply(204),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Search'), 'harbor');
    expect(await screen.findByText(/Manga can't be asked for yet\./, {}, LONG)).toBeInTheDocument();
  });
});

describe('Magazines', () => {
  const LONG = { timeout: 3000 };
  const magazine = (key, title, extra = {}) => ({
    kind: 'magazine', provider: 'name', foreign_id: key, title, poster: null, publisher: null, overview: null,
    issues: 0, have: 0, latest_issue: null, in_bindarr: false, requested: false, ask: false, state: 'none', ...extra,
  });

  it('shows the magazines Bindarr has, then asks for the name as typed', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['magazine'] },
      'GET /api/searches': [],
      'GET /api/search?kind=magazine&q=harbor&keep=false': [
        magazine('harbor-monthly', 'Harbor Monthly', { in_bindarr: true, have: 4, publisher: 'Bay Press', state: 'available' }),
        magazine('harbor', 'harbor', { ask: true }),
      ],
      'POST /api/searches': () => reply(204),
      'POST /api/requests': () => reply(201, { id: 7, kind: 'magazine', title: 'harbor', status: 'pending' }),
    });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Magazines']);
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', "Type a magazine's name");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText('Search'), 'harbor');
    expect(await screen.findByText('Bay Press · 4 issues on the server', {}, LONG)).toBeInTheDocument();
    const monthly = screen.getByRole('heading', { name: 'Harbor Monthly' }).closest('li');
    expect(within(monthly).queryByRole('button', { name: 'Request' })).toBeNull();
    expect(within(monthly).getByRole('img', { name: 'Magazine' })).toBeInTheDocument();
    const typed = screen.getByRole('heading', { name: 'harbor' }).closest('li');
    expect(within(typed).getByText("Ask for it by this name: new issues come once it's approved")).toBeInTheDocument();
    await user.click(within(typed).getByRole('button', { name: 'Request' }));
    expect(await screen.findByRole('status')).toHaveTextContent('harbor is requested and waits for approval.');
    // Only the name: the server makes the id from it.
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'magazine', name: 'harbor' });
  });
});

describe('Podcasts', () => {
  const LONG = { timeout: 3000 };
  const podcast = (id, title, extra = {}) => ({
    kind: 'podcast', provider: 'itunes', foreign_id: id, title, author: null, poster: null, overview: null,
    genres: [], episodes: 0, explicit: false, have: 0, in_audiobookshelf: false, item_id: null,
    requested: false, state: 'none', ...extra,
  });

  it("shows Apple's podcasts with their Explicit mark, and asks by Apple's number", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['podcast'] },
      'GET /api/searches': [],
      'GET /api/search?kind=podcast&q=harbor&keep=false': [
        podcast('1001', 'Harbor Talk', { author: 'Bay Radio', genres: ['Society & Culture'], episodes: 120 }),
        podcast('1002', 'Harbor Nights', { author: 'Late Crew', episodes: 1, explicit: true }),
        podcast('1003', 'Harbor Garden', { in_audiobookshelf: true, have: 2, state: 'available', item_id: 'li-1' }),
      ],
      'POST /api/searches': () => reply(204),
      'POST /api/requests': () => reply(201, { id: 8, kind: 'podcast', title: 'Harbor Talk', status: 'pending' }),
    });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Podcasts']);
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Find a podcast');
    const user = userEvent.setup();
    await user.type(screen.getByLabelText('Search'), 'harbor');
    expect(await screen.findByText('by Bay Radio · Society & Culture · 120 episodes', {}, LONG)).toBeInTheDocument();
    expect(screen.getByText('by Late Crew · 1 episode · Explicit')).toBeInTheDocument();
    const talk = screen.getByRole('heading', { name: 'Harbor Talk' }).closest('li');
    expect(within(talk).getByRole('img', { name: 'Podcast' })).toBeInTheDocument();
    // In words, not only a letter.
    expect(within(screen.getByRole('heading', { name: 'Harbor Nights' }).closest('li')).getByText(/Explicit/)).toBeInTheDocument();
    const garden = screen.getByRole('heading', { name: 'Harbor Garden' }).closest('li');
    expect(within(garden).queryByRole('button', { name: 'Request' })).toBeNull();
    await user.click(within(talk).getByRole('button', { name: 'Request' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Harbor Talk is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'podcast', provider: 'itunes', foreign_id: '1001', name: 'Harbor Talk',
    });
  });
});

describe('YouTube channels', () => {
  const channel = (id, extra = {}) => ({
    id, kind: 'youtube', title: 'Harbor Talk', note: 'YouTube channel', year: null, status: 'approved', user: 'kid',
    error: null, channel: 'https://www.youtube.com/@harbortalk', pinchflat: 'http://pinchflat.test:8945', ...extra,
  });

  it('asks for a channel by its address and name when only YouTube is set up', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['youtube'] },
      'GET /api/searches': [],
      'POST /api/requests': () => reply(201, { id: 9, kind: 'youtube', title: 'Harbor Talk', status: 'pending' }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Ask for a YouTube channel' }));
    const form = screen.getByRole('form', { name: 'Ask for a YouTube channel' });
    // Neither: said at once, nothing sent.
    await user.click(within(form).getByRole('button', { name: 'Ask for it' }));
    expect(within(form).getByRole('alert')).toHaveTextContent("Paste the channel's address, or type its name.");
    expect(fetchMock.mock.calls.some(([, i]) => i && i.method === 'POST')).toBe(false);
    await user.type(within(form).getByLabelText("Channel's address"), ' https://www.youtube.com/@HarborTalk ');
    await user.type(within(form).getByLabelText("Channel's name"), 'Harbor Talk');
    await user.click(within(form).getByRole('button', { name: 'Ask for it' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Harbor Talk is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'youtube', link: 'https://www.youtube.com/@HarborTalk', name: 'Harbor Talk',
    });
    expect(screen.queryByRole('form', { name: 'Ask for a YouTube channel' })).toBeNull();
  });

  it("isn't a search filter, and shows under the search box with other kinds", async () => {
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie', 'youtube'] },
      'GET /api/searches': [],
    });
    renderAt('/search');
    const filters = await screen.findByRole('group', { name: 'What to search' });
    expect(within(filters).getAllByRole('button').map((b) => b.textContent)).toEqual(['All', 'Movies', 'People']);
    expect(screen.getByRole('button', { name: 'Ask for a YouTube channel' })).toBeInTheDocument();
  });

  it('lists approved channels to add, with Pinchflat and Mark done', async () => {
    let added = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?status=approved&kind=youtube': () => reply(200, added ? [] : [channel(9)]),
      // Listed once: not again under Recent requests.
      'GET /api/requests?limit=50': () => reply(200, added ? [] : [channel(9)]),
      'POST /api/requests/9/done': () => {
        added = true;
        return reply(200, channel(9, { status: 'available' }));
      },
    });
    renderAt('/approvals');
    const card = (await screen.findByRole('heading', { name: 'YouTube channels to add' })).closest('.card');
    expect(screen.queryByRole('heading', { name: 'Recent requests' })).toBeNull();
    expect(within(card).getByRole('link', { name: 'https://www.youtube.com/@harbortalk' }))
      .toHaveAttribute('href', 'https://www.youtube.com/@harbortalk');
    expect(within(card).getByRole('link', { name: 'Open Pinchflat to add Harbor Talk' }))
      .toHaveAttribute('href', 'http://pinchflat.test:8945');
    await userEvent.setup().click(within(card).getByRole('button', { name: 'Mark Harbor Talk done' }));
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'YouTube channels to add' })).toBeNull());
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/api/requests/9/done' && i.method === 'POST')).toBe(true);
  });

  it("declines a channel that can't be found, with a reason", async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?status=approved&kind=youtube': [channel(9)],
      'GET /api/requests?limit=50': [],
      'POST /api/requests/9/decline': channel(9, { status: 'declined' }),
    });
    renderAt('/approvals');
    const card = (await screen.findByRole('heading', { name: 'YouTube channels to add' })).closest('.card');
    const user = userEvent.setup();
    await user.click(within(card).getAllByRole('button', { name: 'Decline' })[0]);
    await user.type(within(card).getByLabelText('Why decline Harbor Talk'), 'No such channel.');
    await user.click(within(card).getAllByRole('button', { name: 'Decline' })[1]);
    await waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/requests/9/decline')).toEqual({ reason: 'No such channel.' }));
  });

  it('shows a channel in another alphabet readable, and links it encoded', async () => {
    const link = 'https://www.youtube.com/@%E3%83%8F%E3%83%BC%E3%83%90%E3%83%BC';
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?status=approved&kind=youtube': [channel(9, { channel: link, pinchflat: null })],
      'GET /api/requests?limit=50': [],
    });
    renderAt('/approvals');
    const card = (await screen.findByRole('heading', { name: 'YouTube channels to add' })).closest('.card');
    const shown = within(card).getByRole('link', { name: 'https://www.youtube.com/@\u30cf\u30fc\u30d0\u30fc' });
    expect(shown).toHaveAttribute('href', link);
    // No Pinchflat address saved: the words still fit.
    expect(within(card).getByText(/by hand, in Pinchflat or another tool/)).toBeInTheDocument();
  });

  it("says why a channel couldn't be marked done", async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/requests?status=pending': [],
      'GET /api/requests?status=failed': [],
      'GET /api/requests?status=removed': [],
      'GET /api/requests?status=approved&kind=youtube': [channel(9, { pinchflat: null })],
      'GET /api/requests?limit=50': [],
      'POST /api/requests/9/done': () => reply(409, { detail: 'Only approved YouTube channels can be marked done.' }),
    });
    renderAt('/approvals');
    const card = (await screen.findByRole('heading', { name: 'YouTube channels to add' })).closest('.card');
    // No Pinchflat address saved: no link to it.
    expect(within(card).queryByRole('link', { name: /Open Pinchflat/ })).toBeNull();
    await userEvent.setup().click(within(card).getByRole('button', { name: 'Mark Harbor Talk done' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Only approved YouTube channels can be marked done.');
  });

  it('turns YouTube channel requests on under Connections, with an optional Pinchflat address', async () => {
    let saved = false;
    const fetchMock = mockFetch({
      'GET /api/auth/status': () => reply(200, { ...status(boss), kinds: saved ? ['movie', 'youtube'] : ['movie'] }),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/photos': { badges: true },
      'GET /api/settings/links': { arcadarr: '', bookend: '', arcadarr_default: null },
      'GET /api/settings/youtube': { on: false, pinchflat: '' },
      'PUT /api/settings/youtube': () => {
        saved = true;
        return reply(200, { on: true, pinchflat: 'http://pinchflat.test:8945' });
      },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    const card = await screen.findByRole('form', { name: 'YouTube channels' });
    // Off unless turned on, and it says a person adds each channel.
    const take = await within(card).findByRole('checkbox', { name: 'Take requests for YouTube channels' });
    expect(take).not.toBeChecked();
    expect(within(card).getByText(/someone adds each channel by hand/)).toBeInTheDocument();
    // Links has no Pinchflat box.
    expect(within(screen.getByRole('form', { name: 'Links' })).queryByText('Pinchflat')).toBeNull();
    await user.click(take);
    await user.type(within(card).getByLabelText('Pinchflat address (optional)'), 'http://pinchflat.test:8945');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/youtube')).toEqual({ on: true, pinchflat: 'http://pinchflat.test:8945' });
    expect(within(card).getByRole('checkbox', { name: 'Take requests for YouTube channels' })).toBeChecked();
    // What's set up is read again, so YouTube shows at once.
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => u === '/api/auth/status').length).toBeGreaterThan(1));
  });
});

describe('Subtitles', () => {
  const movie = {
    kind: 'movie', tmdb_id: 603, title: 'The Matrix', original_title: null, year: 1999, date: '1999-03-30',
    tagline: null, overview: 'A hacker.', poster: null, backdrop: null, genres: [], rating: null, votes: 0,
    tmdb_status: 'Released', trailer: null, imdb_id: 'tt0133093', runtime: 136, certification: null,
    requestable: true, state: 'available', mine: false, joinable: false, cast: [], crew: [],
  };
  const there = {
    on_server: true,
    have: [
      { code: 'en', name: 'English', file: true, inside: false },
      { code: 'de', name: 'German', file: false, inside: true },
    ],
    missing: [{ code: 'fr', name: 'French' }],
  };
  const languages = [
    { code: 'en', name: 'English', enabled: true },
    { code: 'fr', name: 'French', enabled: true },
    { code: 'de', name: 'German', enabled: false },
  ];

  it('shows a movie’s languages and asks for a missing one', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie', 'subtitles'] },
      'GET /api/title/movie/603': movie,
      'GET /api/subtitles/movie/603': there,
      'GET /api/subtitles/languages': languages,
      'POST /api/requests': () => reply(201, { id: 9, kind: 'subtitles', title: 'The Matrix', note: 'French subtitles, missing', status: 'pending' }),
    });
    renderAt('/title/movie/603');
    const user = userEvent.setup();
    const part = await screen.findByRole('region', { name: 'Subtitles' });
    expect(part).toHaveTextContent('Subtitles: English, German (in the video)');
    expect(part).toHaveTextContent('Missing: French');
    await user.click(within(part).getByRole('button', { name: 'Ask about subtitles' }));
    const form = within(part).getByRole('form', { name: 'Ask for subtitles for The Matrix' });
    // A missing language is only ever missing.
    expect(within(form).getByLabelText('Language')).toHaveValue('fr');
    expect(within(form).getAllByRole('radio').map((r) => r.value)).toEqual(['missing']);
    // One there as a file: wrong or out of sync; inside the video: only wrong.
    await user.selectOptions(within(form).getByLabelText('Language'), 'en');
    expect(within(form).getAllByRole('radio').map((r) => r.value)).toEqual(['wrong', 'sync']);
    await user.selectOptions(within(form).getByLabelText('Language'), 'de');
    expect(within(form).getAllByRole('radio').map((r) => r.value)).toEqual(['wrong']);
    await user.selectOptions(within(form).getByLabelText('Language'), 'fr');
    await user.click(within(form).getByRole('button', { name: 'Ask for subtitles' }));
    expect(await within(part).findByRole('status')).toHaveTextContent('Asked for: French subtitles, missing. It waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'subtitles', tmdb_id: 603, subtitles: { media: 'movie', language: 'fr', problem: 'missing' },
    });
  });

  it('shows nothing and asks Bazarr nothing while subtitles aren’t set up', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie'] },
      'GET /api/title/movie/603': movie,
      'GET /api/subtitles/movie/603': there,
    });
    renderAt('/title/movie/603');
    expect(await screen.findByRole('heading', { level: 1, name: 'The Matrix' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Subtitles' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith('/api/subtitles'))).toBe(false);
  });

  it('offers asking for a movie on the server with none listed, and skips one not on it', async () => {
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie', 'subtitles'] },
      'GET /api/title/movie/603': movie,
      'GET /api/title/movie/604': { ...movie, tmdb_id: 604, title: 'The Matrix Reloaded', state: 'none' },
      'GET /api/subtitles/movie/603': { on_server: true, have: [], missing: [] },
      'GET /api/subtitles/languages': languages,
      'POST /api/requests': () => reply(201, { id: 9, kind: 'subtitles', title: 'The Matrix', note: 'English subtitles, missing', status: 'approved' }),
    });
    const { unmount } = renderAt('/title/movie/603');
    const user = userEvent.setup();
    const part = await screen.findByRole('region', { name: 'Subtitles' });
    expect(part).toHaveTextContent('No subtitles yet');
    await user.click(within(part).getByRole('button', { name: 'Ask about subtitles' }));
    const form = within(part).getByRole('form', { name: 'Ask for subtitles for The Matrix' });
    // The first of Bazarr's languages once they're in.
    await waitFor(() => expect(within(form).getByLabelText('Language')).toHaveValue('en'));
    await user.click(within(form).getByRole('button', { name: 'Ask for subtitles' }));
    expect(await within(part).findByRole('status')).toHaveTextContent('Bazarr is on it now.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests').subtitles).toEqual({ media: 'movie', language: 'en', problem: 'missing' });
    unmount();
    renderAt('/title/movie/604');
    expect(await screen.findByRole('heading', { level: 1, name: 'The Matrix Reloaded' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/subtitles/movie/604')).toBe(false);
  });

  it('shows each episode’s languages in an open season and asks for one', async () => {
    const show = {
      kind: 'tv', tmdb_id: 1396, tvdb_id: 81189, title: 'Breaking Bad', original_title: null, year: 2008,
      tagline: null, overview: null, poster: null, backdrop: null, genres: [], rating: null, votes: 0,
      tmdb_status: 'Ended', trailer: null, imdb_id: null, runtime: null, certification: null, season_count: 1,
      episode_count: 2, requestable: true, state: 'partial', mine: false, joinable: false, cast: [], crew: [],
      seasons: [{ number: 1, name: 'Season 1', state: 'partial', complete: false, mine: false, joinable: false }],
    };
    const ep = (episode, title) => ({
      episode, title, air_date: '2008-01-20', badge: { stage: 'available' }, has_file: true, free: false, mine: false, joinable: false,
    });
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['tv', 'subtitles'] },
      'GET /api/title/tv/1396': show,
      'GET /api/title/tvdb/81189/season/1?tmdb_id=1396': { season: 1, in_library: true, missing: 0, episodes: [ep(1, 'Pilot'), ep(2, "Cat's in the Bag")] },
      'GET /api/subtitles/tv/81189/season/1': { episodes: { 1: there, 2: { have: [], missing: [{ code: 'en', name: 'English' }] } } },
      'GET /api/subtitles/languages': languages,
      'POST /api/requests': () => reply(201, { id: 9, kind: 'subtitles', title: 'Breaking Bad', note: 'Season 1, episode 2: English subtitles, missing', status: 'pending' }),
    });
    renderAt('/title/tv/1396');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Season 1 episodes' }));
    const list = await screen.findByRole('list', { name: 'Season 1 episodes' });
    expect(await within(list).findByText('Subtitles: English, German (in the video)')).toBeInTheDocument();
    expect(within(list).getByText('Missing: English')).toBeInTheDocument();
    await user.click(within(list).getByRole('button', { name: 'Ask about subtitles for episode 2' }));
    const form = within(list).getByRole('form', { name: 'Ask for subtitles for episode 2' });
    await user.click(within(form).getByRole('button', { name: 'Ask for subtitles' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Asked for: Season 1, episode 2: English subtitles, missing. It waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({
      kind: 'subtitles', tvdb_id: 81189, subtitles: { media: 'episode', season: 1, episode: 2, language: 'en', problem: 'missing' },
    });
  });

  it('shows nothing when Bazarr has nothing to say', async () => {
    mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie', 'subtitles'] },
      'GET /api/title/movie/603': movie,
      'GET /api/subtitles/movie/603': {},
    });
    renderAt('/title/movie/603');
    expect(await screen.findByRole('heading', { level: 1, name: 'The Matrix' })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Loading…')).not.toBeInTheDocument());
    expect(screen.queryByRole('region', { name: 'Subtitles' })).not.toBeInTheDocument();
  });

  it('shows the languages on My requests and warns about a file Bazarr didn’t make', async () => {
    const ready = { id: 4, kind: 'movie', title: 'The Matrix', year: 1999, tmdb_id: 603, status: 'available', poster: null, user_id: 2, created_at: '2026-12-30T10:00:00Z' };
    const asked = {
      id: 5, kind: 'subtitles', title: 'The Matrix', note: 'Spanish subtitles, wrong', status: 'pending', poster: null, user_id: 2,
      created_at: '2026-12-30T11:00:00Z',
      subtitles: { media: 'movie', language: 'es', problem: 'wrong', tmdb_id: 603, bazarr_made: false },
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': { ...status(kid), kinds: ['movie', 'subtitles'] },
      [MINE]: minePage([asked, ready]),
      'POST /api/subtitles/requests': { 4: there },
    });
    renderAt('/requests');
    expect(await screen.findByText('Subtitles: English, German (in the video)')).toBeInTheDocument();
    expect(screen.getByText('Missing: French')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/subtitles/requests')).toEqual({ ids: [4] });
    expect(screen.getByText(/Bazarr didn't make these subtitles/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'The Matrix (Spanish subtitles, wrong)' })).toHaveAttribute('href', '/title/movie/603');
  });
});
