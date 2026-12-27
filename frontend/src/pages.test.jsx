import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import App from './App.jsx';
import { checkedWhen, lookingLines } from './looking.js';
import { emptyBefore, whenWords } from './recent.js';
import { inSeries, missing, placeLine, standLine, tooMany, unitsOf } from './series.js';
import { unlistedLines, webLink } from './unlisted.js';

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
const boss = { id: 1, username: 'Boss', display_name: null, is_admin: true, must_change_password: false };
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
    mockFetch({ 'GET /api/auth/status': status(kid), 'GET /api/search?kind=movie&q=matrix': slow.answer });
    renderAt('/search');
    const box = await screen.findByLabelText('Search');
    fireEvent.change(box, { target: { value: 'matrix' } });
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole('button', { name: 'Search' }));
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

  it('clears the old answer on every search, and names the search', async () => {
    const answers = [later([]), later([]), later([])];
    let n = 0;
    const next = () => answers[n++].answer();
    mockFetch({
      'GET /api/auth/status': status(kid),
      'GET /api/search?kind=movie&q=The%20Clockwork%20Orchard': next,
      'GET /api/search?kind=movie&q=Harbor%20of%20Glass': next,
    });
    renderAt('/search');
    const user = userEvent.setup();
    const box = await screen.findByLabelText('Search');
    await user.type(box, 'The Clockwork Orchard{Enter}');
    expect(screen.getByText('Searching for “The Clockwork Orchard”…')).toBeInTheDocument();
    await answers[0].give();
    expect(await screen.findByText('Nothing found for “The Clockwork Orchard”')).toBeInTheDocument();
    // Other words: the old answer is gone before Search is even pressed.
    await user.clear(box);
    await user.type(box, 'Harbor of Glass');
    expect(screen.queryByText(/Nothing found/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(screen.queryByText(/Nothing found/)).toBeNull();
    expect(screen.getByText('Searching for “Harbor of Glass”…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeInTheDocument();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await answers[1].give();
    expect(await screen.findByText('Nothing found for “Harbor of Glass”')).toBeInTheDocument();
    // The same words again start over too.
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(screen.queryByText(/Nothing found/)).toBeNull();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await answers[2].give();
    expect(await screen.findByText('Nothing found for “Harbor of Glass”')).toBeInTheDocument();
  });

  it('shows that it searched even when the answer is instant', async () => {
    mockFetch({ 'GET /api/auth/status': status(kid), 'GET /api/search?kind=movie&q=matrix': [matrix] });
    renderAt('/search');
    fireEvent.change(await screen.findByLabelText('Search'), { target: { value: 'matrix' } });
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole('button', { name: 'Search' }));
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
    const box = await screen.findByLabelText('Search');
    await user.type(box, 'mat{Enter}');
    // Other words can be searched for without waiting.
    await user.type(box, 'rix{Enter}');
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeInTheDocument();
    await first.give();
    expect(screen.queryByText('Old answer')).toBeNull();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await second.give();
    expect(await screen.findByText('The Matrix')).toBeInTheDocument();

    // Picking another kind drops a running search too.
    cleanup();
    const movies = later([matrix]);
    mockFetch({ 'GET /api/auth/status': status(kid), 'GET /api/search?kind=movie&q=matrix': movies.answer });
    renderAt('/search');
    await user.type(await screen.findByLabelText('Search'), 'matrix{Enter}');
    await user.click(screen.getByRole('button', { name: 'TV' }));
    expect(screen.queryByTestId('searching')).toBeNull();
    await movies.give();
    expect(screen.queryByText('The Matrix')).toBeNull();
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
    await user.type(await screen.findByLabelText('Search'), 'matrix');
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
      // Read again after the search, so it knows about this one too.
      expect(fetchMock.mock.calls.filter(([u]) => u === '/api/searches').length).toBeGreaterThan(2);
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
        'GET /api/search?kind=book&q=Hyperion': slow.answer, 'GET /api/search?kind=movie&q=Hyperion': [matrix],
      });
      renderAt('/search');
      const user = userEvent.setup();
      await screen.findByText('hyperion');
      await user.type(screen.getByLabelText('Search'), 'Hyperion');
      await user.click(screen.getByRole('button', { name: 'Search' })); // movies: never looked for
      expect(await screen.findByText('The Matrix')).toBeInTheDocument();
      expect(screen.queryByText(/You searched for this/)).toBeNull();
      await user.click(screen.getByRole('button', { name: 'Books' }));
      await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.type(await screen.findByLabelText('Search'), 'up');
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    expect(JSON.parse(window.localStorage.getItem('requestarr.myRequests'))).toEqual({ show: 'ready', kind: 'book', sort: 'title' });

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
    expect(screen.getByText(/Waiting for approval/)).toBeInTheDocument();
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
  it('opens on Connections and moves between sections by tab or drop-down', async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
      'GET /api/settings/alerts': ALERT_SETTINGS,
    });
    renderAt('/settings');
    expect(await screen.findByLabelText('TMDB key')).toBeInTheDocument();
    expect(screen.getByLabelText('Settings section')).toHaveValue('connections');
    const user = userEvent.setup();
    await user.click(screen.getByRole('link', { name: 'Email' }));
    expect(await screen.findByLabelText('Mail provider')).toBeInTheDocument();
    expect(screen.queryByLabelText('TMDB key')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Settings section')).toHaveValue('email');
    await user.selectOptions(screen.getByLabelText('Settings section'), 'connections');
    expect(await screen.findByLabelText('TMDB key')).toBeInTheDocument();
  });

  it("shows the server's version at the bottom", async () => {
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': {},
      'GET /api/settings/tmdb': { key_set: false },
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
    vi.stubGlobal('confirm', vi.fn(() => true));
    renderAt('/settings/apps');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('App name'), 'The Vault');
    await user.click(screen.getByRole('button', { name: 'Make a key' }));
    expect(await screen.findByText('rqa_abcd-made-up-for-the-test')).toBeInTheDocument();
    expect(screen.getByText(/It won't be shown again/)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/apps')).toEqual({ name: 'The Vault' });
    await user.click(screen.getByRole('button', { name: 'Remove the key for The Vault' }));
    await vi.waitFor(() => expect(screen.queryByText('rqa_abcd-made-up-for-the-test')).not.toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Remove the key for The Vault' })).not.toBeInTheDocument();
  });
});

describe('Connections', () => {
  it('tests Radarr, loads its folders and saves without showing the key again', async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { radarr: { ...none, minimum_availability: 'released' }, sonarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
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
        url: 'http://192.168.1.10:7878', root_folder: '/movies', quality_profile_id: 7,
        quality_profile_name: 'Space saver', minimum_availability: 'released', api_key_set: true, ready: true,
      },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Radarr address'), 'http://192.168.1.10:7878');
    await user.type(screen.getByLabelText('Radarr API key'), 'pasted-key');
    await user.click(screen.getAllByRole('button', { name: 'Test and load folders' })[0]);
    expect(await screen.findByText('Connected to Radarr 5.0.0.')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Radarr quality profile'), '7');
    await user.click(screen.getAllByRole('button', { name: 'Save' })[0]);
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/radarr')).toEqual({
      url: 'http://192.168.1.10:7878', api_key: 'pasted-key', root_folder: '/movies',
      quality_profile_id: 7, minimum_availability: 'released',
    });
    expect(screen.getByText('Connected')).toBeInTheDocument();
    // Saved, it shows read-only until Edit: no fields to change by accident.
    expect(screen.queryByLabelText('Radarr API key')).not.toBeInTheDocument();
    expect(screen.getByText('Space saver')).toBeInTheDocument();
    expect(screen.getByText('Once released')).toBeInTheDocument();
    expect(screen.getByText('Saved (hidden)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Radarr' }));
    expect(screen.getByLabelText('Radarr API key')).toHaveValue('');
    expect(screen.getByLabelText('Radarr address')).toHaveValue('http://192.168.1.10:7878');
    expect(screen.getByLabelText('Radarr address')).toHaveFocus();
    await user.clear(screen.getByLabelText('Radarr address'));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('http://192.168.1.10:7878')).toBeInTheDocument();
    expect(screen.queryByLabelText('Radarr address')).not.toBeInTheDocument();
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
      // Sonarr has the longest list: six lines.
      await waitFor(() => expect(room()).toEqual([`${longest}px`, '120px']));
      // The open form makes the page longer, so a scroll bar takes some width.
      width.mockReturnValue(1185);
      await user.click(edit);
      expect(screen.getByLabelText('Sonarr address')).toBeInTheDocument();
      expect(room()).toEqual([`${longest}px`, '120px']);
      // A smaller window is measured afresh; Bindarr has the longest list now.
      width.mockReturnValue(900);
      await user.click(screen.getByRole('button', { name: 'Edit TMDB' }));
      await waitFor(() => expect(room()[1]).toBe('40px'));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
      'GET /api/search?kind=book&q=hyperion': [book],
      'GET /api/search?kind=movie&q=hyperion': [matrix],
      'POST /api/requests/unlisted': () => reply(409, { detail: "You already asked for that book. It's on your My requests." }),
    });
    renderAt('/search');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Search'), 'hyperion');
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText('The Matrix')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: "Can't find it? Ask for it" })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Books' }));
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
      'Still looking. Last checked today at 9:15 am. No copy has turned up yet, and it keeps checking by itself.',
    )).toBeInTheDocument();
    const both = within(row('Persuasion by Jane Austen (ebook and audiobook)'));
    expect(both.getByText(/^Ebook: still looking\. Last checked today at 9:05 pm\./)).toBeInTheDocument();
    expect(both.getByText('Audiobook: waiting for its first check. After that it keeps checking by itself.')).toBeInTheDocument();
    expect(row('Lady Susan by Jane Austen (ebook)')).not.toHaveTextContent(/looking|check/);
    expect(row('Lady Susan by Jane Austen (ebook)')).toHaveTextContent('Approved, being found');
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
    expect(await screen.findByText(/^Still looking\. Last checked today at 9:15 am\./)).toBeInTheDocument();
  });

  it('puts the time in words', () => {
    const now = new Date(2026, 11, 16, 8, 0);
    expect(checkedWhen(new Date(2026, 11, 16, 0, 5).toISOString(), now)).toBe('today at 12:05 am');
    expect(checkedWhen(new Date(2026, 11, 15, 12, 30).toISOString(), now)).toBe('yesterday at 12:30 pm');
    expect(checkedWhen(new Date(2026, 11, 3, 9, 15).toISOString(), now)).toBe('Dec 3 at 9:15 am');
    // The last look found one that didn't work out: "no copy yet" would be wrong.
    const found = [{ format: 'ebook', last_searched_at: new Date(2026, 11, 16, 7, 0).toISOString(), misses: 0 }];
    expect(lookingLines(found, false, now)).toEqual(['Still looking. Last checked today at 7:00 am. It keeps checking by itself.']);
    expect(lookingLines(undefined, true)).toEqual([]);
  });
});

describe('Following requests and problems', () => {
  it('shows downloading and reports a problem with a ready request', async () => {
    const ready = { ...pendingReq, id: 7, status: 'available', available_at: '2026-12-10T20:00:00+00:00' };
    const busy = { ...pendingReq, id: 8, title: 'Up', year: 2009, status: 'downloading' };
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
    await user.type(await screen.findByLabelText('Search'), 'matrix');
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    expect(screen.getByText(/Wrong language · At 1:12:30 · kid · .* · In progress/)).toBeInTheDocument();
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
    await user.click(await screen.findByRole('button', { name: 'Report a problem' }));
    await user.click(await screen.findByLabelText('No sound, or sound out of sync'));
    await user.selectOptions(await screen.findByLabelText('Season'), '1');
    const episode = screen.getByLabelText('Episode');
    expect(within(episode).getByText('2. Cat (not on the server)')).toBeInTheDocument();
    await user.selectOptions(episode, '1');
    await user.type(screen.getByLabelText(/When does it happen/), '12:30');
    await user.click(screen.getByRole('button', { name: 'Send report' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Thanks. An admin will look at it.');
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
      hooks: { radarr: '/api/hooks/radarr?token=abc' },
      last: { radarr: { at: '2026-12-10T20:00:00+00:00', checked: 2, changed: 1, ready: 1, problems: [] } },
    };
    mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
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
    await user.click(screen.getByRole('button', { name: 'Check now' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Checked 3 requests: 1 moved on, 1 ready.');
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
    expect(screen.getByText(/uses the TMDB API but is not endorsed or certified by TMDB/)).toBeInTheDocument();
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
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'PUT /api/settings/tmdb': { key_set: true },
    });
    renderAt('/settings/connections');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('TMDB key'), 'tmdb-key-0123456789');
    await user.click(screen.getByRole('button', { name: 'Check and save' }));
    expect(await screen.findByText('Key saved')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/tmdb')).toEqual({ key: 'tmdb-key-0123456789' });
    expect(screen.queryByLabelText('TMDB key')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit TMDB' }));
    expect(screen.getByLabelText('TMDB key')).toHaveValue('');
  });

  it('gives anime its own Sonarr folder and profile', async () => {
    const none = { url: null, root_folder: null, quality_profile_id: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/settings/services': { sonarr: { ...none, anime_root_folder: null, anime_quality_profile_id: null } },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/tmdb': { key_set: false },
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
    await user.type(await screen.findByLabelText('Sonarr address'), 'http://192.168.1.10:8989');
    await user.type(screen.getByLabelText('Sonarr API key'), 'pasted-key');
    await user.click(screen.getByRole('button', { name: 'Test and load folders' }));
    await user.selectOptions(await screen.findByLabelText('Sonarr anime folder'), '/anime');
    await user.selectOptions(screen.getByLabelText('Sonarr anime quality profile'), '7');
    await user.click(screen.getAllByRole('button', { name: 'Save' })[0]);
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/services/sonarr')).toEqual({
      url: 'http://192.168.1.10:8989', api_key: 'pasted-key', root_folder: '/tv', quality_profile_id: 4,
      anime_root_folder: '/anime', anime_quality_profile_id: 7,
    });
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
    expect(await screen.findByLabelText('2 new')).toBeInTheDocument();
    await user.type(await screen.findByLabelText('My email address'), 'kid@example.test');
    expect(screen.queryByLabelText('My request was approved')).not.toBeInTheDocument();
    await user.click(screen.getByLabelText('Email me my alerts'));
    expect(screen.getByText(/An admin still has to set up email/)).toBeInTheDocument();
    expect(screen.getByLabelText('My request is ready')).toBeChecked();
    await user.click(screen.getByLabelText('My request was approved'));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.');
    expect(bodyOf(fetchMock, 'PUT', '/api/account/alerts')).toEqual({
      email: 'kid@example.test', email_alerts: true, email_events: ['request_ready'],
    });
    expect(screen.getByLabelText('My request was approved')).not.toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Send me a test' }));
    expect(
      await screen.findByText("Test sent. Alerts page: sent. Email: The mail account isn't set up yet (Settings, Email)."),
    ).toBeInTheDocument();
  });

  it('sets up email from a provider list and keeps the password hidden', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/settings/services': { bindarr: none },
      'GET /api/settings/limits': { days: 7, defaults: { movie: null, tv: null, book: null, game: null } },
      'GET /api/settings/tmdb': { key_set: false },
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
    const pick = await screen.findByLabelText('Mail provider');
    expect(screen.getByRole('button', { name: 'Save email' })).toBeDisabled();

    // Outlook.com can't be used, and says so.
    await user.selectOptions(pick, 'outlook');
    expect(screen.getByText(/Outlook.com can't send Requestarr's alerts/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Send from this address')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save email' })).toBeDisabled();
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
    await user.click(screen.getByRole('button', { name: 'Save email' }));
    expect(await screen.findByText('Saved. Send a test email to check it.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/alerts')).toEqual({
      smtp_provider: 'gmail', public_url: '', smtp_host: '', smtp_port: null, smtp_security: 'starttls',
      smtp_username: '', smtp_from: 'requests@example.com', smtp_from_name: 'Our Requests', smtp_password: 'app-password',
    });
    // Saved, it reads back without the password, and changes only after Edit.
    expect(screen.queryByLabelText('Mail password or key')).not.toBeInTheDocument();
    expect(screen.getByText('Our Requests <requests@example.com>')).toBeInTheDocument();
    expect(screen.getByText('Gmail')).toBeInTheDocument();
    expect(screen.queryByText('app-password')).not.toBeInTheDocument();
    expect(screen.getByText('Saved (hidden)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Email' }));
    expect(screen.getByLabelText('Mail provider')).toHaveFocus();
    expect(screen.getByLabelText('Mail password or key')).toHaveValue('');
    expect(screen.getByLabelText('Mail password or key')).toHaveAttribute('placeholder', 'Saved (paste a new one to change it)');
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    await user.type(screen.getByLabelText('Test email address'), 'me@example.test');
    await user.click(screen.getByRole('button', { name: 'Send test email' }));
    expect(await screen.findByText('Test email sent. Check that inbox (and its spam folder).')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/settings/alerts/test')).toEqual({ to: 'me@example.test' });
  });
});

describe('Profiles copied from Ombi', () => {
  it('marks them and sets a first password', async () => {
    const limits = { movie: null, tv: null, book: null, game: null };
    const copied = {
      id: 5, username: 'kiddo', display_name: 'Kid', role: 'user', is_admin: false, is_active: true,
      must_change_password: true, has_password: false, auto_approve: false, limits,
    };
    const fetchMock = mockFetch({
      'GET /api/auth/status': status(boss),
      'GET /api/alerts/count': { unread: 0 },
      'GET /api/users': [{ ...boss, role: 'admin', is_active: true, has_password: true, auto_approve: false, limits }, copied],
      'POST /api/users/5/password': { ...copied, has_password: true },
    });
    renderAt('/users');
    const user = userEvent.setup();
    const onlyThese = await screen.findByLabelText('1 needs a first password: show only these');
    expect(screen.getByText(/· needs a first password/)).toBeInTheDocument();
    expect(screen.getAllByRole('row')).toHaveLength(2);
    await user.click(onlyThese);
    expect(screen.getAllByRole('row')).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Set first password' }));
    await user.type(screen.getByLabelText('Temporary password for kiddo'), 'first password 1');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await vi.waitFor(() => expect(bodyOf(fetchMock, 'POST', '/api/users/5/password')).toEqual({ password: 'first password 1' }));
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
      'GET /api/settings/tracking': { minutes: 5, hooks: {}, last: {} },
      'GET /api/settings/alerts': ALERT_SETTINGS,
      'GET /api/settings/ombi': { url: null, api_key_set: false },
      'GET /api/settings/apps': [],
      'PUT /api/settings/ombi': { url: 'http://192.168.1.10:3579', api_key_set: true, users: 4 },
      'GET /api/settings/ombi/import': null,
      'POST /api/settings/ombi/import': (init) => {
        const dry = JSON.parse(init.body).dry_run;
        const lines = dry
          ? ['Trial run: nothing was saved.', 'New profiles: 3 (kiddo, mom, olduser)', 'Requests: 3 movies, 2 shows']
          : ['Copied from Ombi.', 'New profiles: 3 (kiddo, mom, olduser)', 'Requests: 3 movies, 2 shows'];
        const result = { dry_run: dry, lines, new_profiles: 3, movies: 3, shows: 2 };
        return reply(202, { ...ombiJob(dry), state: 'done', step: 'Finishing', result });
      },
    });
    renderAt('/settings/ombi');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Ombi address'), 'http://192.168.1.10:3579');
    await user.type(screen.getByLabelText('Ombi API key'), 'ombi-key-123');
    expect(screen.queryByRole('button', { name: 'Trial run' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Connect to Ombi' }));
    expect(await screen.findByText('Connected. Ombi has 4 users. Do a trial run next.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/ombi')).toEqual({ url: 'http://192.168.1.10:3579', api_key: 'ombi-key-123' });
    // Connected, the address and key read back and change only after Edit.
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

describe("Who's who after a trial run", () => {
  it('sends an Ombi user to a profile already here', async () => {
    const none = { url: null, api_key_set: false, ready: false };
    const profiles = [{ id: 1, username: 'Riley', role: 'admin' }];
    let saved = {};
    const result = {
      dry_run: true,
      lines: ['Trial run: nothing was saved.', 'New profiles: 2 (Morgan, kiddo)'],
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
    const morgan = within(who).getByLabelText('Profile for Morgan');
    expect(morgan).toHaveValue('0');
    expect(within(who).getByText(/Morgan \(Ombi admin\)/)).toBeInTheDocument();
    expect(within(who).getByLabelText('Profile for Riley')).toHaveValue('1');
    expect(screen.getByRole('button', { name: 'Copy now' })).toBeEnabled();

    await user.selectOptions(morgan, 'Riley (already here)');
    expect(await screen.findByText('Saved. Do a trial run again to check it before copying.')).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'PUT', '/api/settings/ombi/matches')).toEqual({ matches: { 'u-m': 1 } });
    expect(within(who).getByLabelText('Profile for Morgan')).toHaveValue('1');
    // The totals changed, so copying waits for another trial run.
    expect(screen.getByRole('button', { name: 'Copy now' })).toBeDisabled();
  });
});

describe('Delete my profile', () => {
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
    vi.stubGlobal('confirm', vi.fn(() => true));
    renderAt('/account');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Delete my profile…' }));
    await user.type(screen.getByLabelText('Password to delete my profile'), 'first password 1');
    await user.click(screen.getByRole('button', { name: 'Delete for good' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(bodyOf(fetchMock, 'POST', '/api/account/delete')).toEqual({ password: 'first password 1' });
    expect(screen.getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy');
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
    const trailerButton = screen.getByRole('button', { name: 'Watch the trailer' });
    await user.click(trailerButton);
    const dialog = screen.getByRole('dialog', { name: 'Trailer: The Matrix' });
    const player = within(dialog).getByTitle('Trailer: The Matrix');
    expect(player).toHaveAttribute('src', 'https://www.youtube-nocookie.com/embed/vKQi3bBA1y8?autoplay=1&rel=0');
    expect(player).toHaveAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
    expect(within(dialog).getByRole('link', { name: 'Play on YouTube' })).toHaveAttribute('href', 'https://www.youtube.com/watch?v=vKQi3bBA1y8');
    expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trailerButton).toHaveFocus();
    await user.click(trailerButton);
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'IMDb' })).toHaveAttribute('href', 'https://www.imdb.com/title/tt0133093/');
    const cast = screen.getByRole('region', { name: 'Cast' });
    expect(within(cast).getByRole('link', { name: /Keanu Reeves/ })).toHaveAttribute('href', '/person/6384');
    expect(within(cast).getByText('Neo')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Lana Wachowski' })).toHaveAttribute('href', '/person/9340');
    await user.click(screen.getByRole('button', { name: 'Request The Matrix' }));
    expect(await screen.findByRole('status')).toHaveTextContent('The Matrix is requested and waits for approval.');
    expect(bodyOf(fetchMock, 'POST', '/api/requests')).toEqual({ kind: 'movie', tmdb_id: 603 });
    expect(await screen.findByText('You asked for it')).toBeInTheDocument();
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
    expect(screen.getByText('33 episodes')).toBeInTheDocument();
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
    expect(screen.getByText(/^Born September 2, 1964 in Beirut, Lebanon \(age \d+\)$/)).toBeInTheDocument();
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    expect(tooMany(todo, both, { limit: 0, remaining: 0, days: 7 })).toBe("Your profile isn't set up to request books.");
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
      'Audiobook: still looking. Last checked today at 9:15 am. No copy has turned up yet, and it keeps checking by itself.',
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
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
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('link', { name: 'Saga' })).toHaveAttribute('href', '/comic/run/99');
    expect(screen.getByText('2012 · Image · 3 issues')).toBeInTheDocument();
    expect(screen.getByText('Space opera.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request run: Saga' })).toBeInTheDocument();
  });
});
