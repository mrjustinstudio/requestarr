// Nothing runs off the screen or out of its box: the sign-in page, and every
// main page as a member and as an admin, at 320, 390, 768 and 1440 px, in
// English and in German (its words are among the longest), with the account
// menu and the phone menu open, and Search with made-up results of every kind
// (long titles, a long unbroken word, pictures, Notify me, a problem report
// open). On each it fails if:
// - the page is wider than the screen;
// - a part ends past the screen's left or right edge;
// - a part is cut off sideways by a box around it (a card that hides what
//   overflows would otherwise hide a cut-off button), or runs sideways out of
//   a box that scrolls up and down. Text cut short on purpose (ending in "…")
//   and rows made to scroll sideways (poster rows, tabs, code) are fine;
// - the words in a button, label or line run out of its sides or its bottom;
// - a cover or picture is drawn in another shape than its own (stretched or
//   squashed): a box that sets its shape (aspect-ratio), a picture drawn
//   stretched, or a picture far taller than a cover.
//
// The "widths" project runs after "first-run" (playwright.config.js), which
// makes the admin account on a fresh copy. It makes its own member for each
// test (a long one-word shown name, its own password) and removes it after.
// On a copy that already has people, run it alone: `--project widths
// --no-deps` with E2E_USER/E2E_PASS (and E2E_MEMBER/E2E_MEMBER_PASS to use an
// existing member instead). E2E_WIDTH_SEARCH=<word> searches the copy's own
// titles instead of the made-up results; E2E_WIDTH_PATHS adds pages (title
// pages, comma-separated); E2E_WIDTHS picks other widths; E2E_LANGUAGES other
// languages (en, de, es, fr, pt-BR). Searches aren't kept in anyone's recent
// searches, and each person's language is put back after.
import { randomBytes } from 'node:crypto';
import { expect, test } from '@playwright/test';

const ADMIN = { name: process.env.E2E_USER || 'e2e-admin', pass: process.env.E2E_PASS };
if (!ADMIN.pass) throw new Error('E2E_PASS is not set: run the check with e2e/playwright.config.js');
const OWN_MEMBER = process.env.E2E_MEMBER ? { name: process.env.E2E_MEMBER, pass: process.env.E2E_MEMBER_PASS } : null;
if (OWN_MEMBER && !OWN_MEMBER.pass) throw new Error('E2E_MEMBER is set without E2E_MEMBER_PASS');
const MADE_MEMBER = 'e2e-member';
// One long made-up word, for the member's shown name: a name typed as one word
// wraps. Also how a member left by a stopped run is known to be this check's.
const LONG_NAME = 'Maximilianawilhelminafeatherstonehaughcholmondeley';
const WIDTHS = (process.env.E2E_WIDTHS || '320,390,768,1440').split(',').map(Number);
// The language saved for the account, its region, the page's lang and the
// Report button's word.
const PLACES = {
  en: ['en-US', 'US', 'Report'],
  de: ['de-DE', 'DE', 'Melden'],
  es: ['es-ES', 'ES', 'Informar'],
  fr: ['fr-FR', 'FR', 'Signaler'],
  'pt-BR': ['pt-BR', 'BR', 'Relatar'],
};
const LANGS = (process.env.E2E_LANGUAGES || 'en,de').split(',').map((l) => l.trim());
for (const l of LANGS) if (!PLACES[l]) throw new Error(`E2E_LANGUAGES: no language ${l}`);
const EXTRA = (process.env.E2E_WIDTH_PATHS || '').split(',').map((p) => p.trim()).filter(Boolean);
const OWN_WORDS = process.env.E2E_WIDTH_SEARCH || '';
const MEMBER_PAGES = ['/', '/requests', '/problems', '/alerts', '/account', ...EXTRA];
const ADMIN_PAGES = [...MEMBER_PAGES, '/approvals', '/users', '/free-up', '/settings', '/settings/connections',
  '/settings/sign-in', '/settings/requests', '/settings/roles', '/settings/email', '/settings/webhooks',
  '/settings/apps', '/settings/ombi', '/settings/seerr', '/system/status', '/system/tasks', '/system/backup',
  '/system/updates', '/system/events', '/system/logs', '/no-such-page'];

// A stuck click or page waits this long, not the whole test's time.
test.use({ actionTimeout: 15_000, navigationTimeout: 30_000 });

// Made-up search results (no real titles or people), every kind's card with
// the longest lines it can have. Pictures are made-up plain squares of colour,
// served by the test: one tall, one wide, so a cover crops either to its shape.
const TALL = '/e2e-made-up-tall.png';
const WIDE = '/e2e-made-up-wide.png';
const PICTURES = {
  [TALL]: 'iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAIAAAA2iEnWAAAAEElEQVR4nGOIisoDIgYUCgBG+wbNLUNumAAAAABJRU5ErkJggg==',
  [WIDE]: 'iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAEElEQVR4nGPIi4qCIAY4CwBEhAbNzPeHoQAAAABJRU5ErkJggg==',
};
const LONG = 'Harbor of the Extraordinarily Long and Winding Afternoon Tide';
const WORD = 'Seasidegardeningandsmallboatbuildingquarterlyreview';
const ABOUT = `A long description with one very long word, ${WORD}, and enough words after it to fill three lines on a phone.`;
const BY = 'The Independent Coastal Broadcasting and Publishing Cooperative of the Northern Harbors';
const BADGE = { stage: 'available', percent: null, left: null, episode: null, release: null, note: null };
const ASKED = { stage: 'pending', percent: null, left: null, episode: null, release: null, note: null };
const NONE = { mine: false, joinable: false, request_ids: [], play: null };
// Someone else asked for it: this person gets Notify me.
const THEIRS = { mine: false, joinable: true, request_ids: [], play: null, requested: true, state: 'pending', badge: ASKED };
const format = (f, state = 'none', joinable = false) => ({
  format: f, available: state === 'available', wanted: false, requested: state === 'pending', state, mine: false, joinable,
});
const MADE_UP = {
  movie: [
    { ...NONE, kind: 'movie', title: `${LONG}: The Film`, year: 2026, tmdb_id: 990001, imdb_id: null, overview: ABOUT, poster: TALL,
      in_library: false, has_file: false, monitored: false, requested: false, on_media_only: false, state: 'none', badge: null },
    { ...NONE, kind: 'movie', title: WORD, year: 2025, tmdb_id: 990002, imdb_id: null, overview: ABOUT, poster: WIDE,
      in_library: true, has_file: true, monitored: true, requested: false, on_media_only: false, state: 'available', badge: BADGE },
    { ...THEIRS, kind: 'movie', title: `${LONG}: The Sequel`, year: 2027, tmdb_id: 990010, imdb_id: null, overview: ABOUT,
      poster: null, in_library: false, has_file: false, monitored: true, on_media_only: false },
  ],
  tv: [
    { ...NONE, kind: 'tv', title: `${LONG}: The Series`, year: 2024, tvdb_id: 990003, tmdb_id: null, imdb_id: null, overview: ABOUT,
      poster: TALL, in_library: true, state: 'none', badge: null,
      seasons: Array.from({ length: 12 }, (_, i) => ({ number: i + 1, monitored: i < 2, episodes: 10, have: i < 2 ? 10 : 0,
        complete: i < 2, requested: false, state: i < 2 ? 'available' : 'none', mine: false, joinable: false })) },
  ],
  book: [
    { ...NONE, kind: 'book', title: `${LONG}: A Novel in Several Parts`, author: BY, authors: [BY], series: `The ${WORD} Cycle`,
      series_position: 12, series_id: null, year: 2026, provider: 'google_books', foreign_id: 'made-up-1', isbn13: null,
      overview: ABOUT, poster: WIDE, in_library: true, state: 'available', badge: BADGE,
      formats: [format('ebook', 'available'), format('audiobook')] },
    { ...NONE, kind: 'book', title: WORD, author: BY, authors: [BY], series: null, series_position: null, series_id: null, year: 2025,
      provider: 'google_books', foreign_id: 'made-up-2', isbn13: null, overview: '', poster: null, in_library: false, state: 'none',
      badge: null, formats: [format('ebook'), format('audiobook')] },
    { ...NONE, kind: 'book', title: `${LONG}: The Prequel`, author: BY, authors: [BY], series: null, series_position: null,
      series_id: null, year: 2027, provider: 'google_books', foreign_id: 'made-up-3', isbn13: null, overview: ABOUT, poster: TALL,
      in_library: false, state: 'pending', badge: ASKED, formats: [format('ebook', 'pending', true), format('audiobook', 'pending', true)] },
  ],
  comic: [
    { ...NONE, kind: 'comic', scope: 'run', id: 990004, target: '4050-990004', title: `${LONG}: The Comic`, year: 2026, publisher: BY,
      poster: TALL, deck: ABOUT, issue_count: 120, have: 0, followed: false, requested: false, state: 'none', badge: null },
  ],
  music: [
    { ...NONE, kind: 'music', scope: 'album', provider: 'musicbrainz', foreign_id: 'e2e00000-0000-4000-8000-000000000001',
      title: `${LONG}: Songs`, artist: BY, year: 2026, poster: WIDE, state: 'none', badge: null, tracks_have: 0, tracks_total: 0 },
    { ...NONE, kind: 'music', scope: 'album', provider: 'musicbrainz', foreign_id: 'e2e00000-0000-4000-8000-000000000002',
      title: WORD, artist: BY, year: 2025, poster: null, state: 'available', badge: BADGE, tracks_have: 12, tracks_total: 12 },
  ],
  manga: [
    { ...NONE, kind: 'manga', provider: 'anilist', foreign_id: '990007', title: `${LONG}: The Manga`, year: 2015, poster: TALL,
      author: BY, authors: [BY], overview: ABOUT, volumes: 42, status_word: 'RELEASING', have: 0, in_bindarr: false,
      requested: false, state: 'none', badge: null },
  ],
  game: [
    { ...NONE, kind: 'game', title: `${LONG}: The Game`, year: 1996, provider: 'igdb', foreign_id: '990008', platform: 'e2e',
      platform_name: 'The Made-Up Entertainment System Deluxe Edition', poster: WIDE, overview: ABOUT, state: 'none', badge: null },
  ],
  magazine: [
    { ...NONE, kind: 'magazine', provider: 'name', foreign_id: 'made-up-quarterly', title: `${LONG} Quarterly`, poster: TALL,
      publisher: BY, overview: null, issues: 120, have: 120, latest_issue: '2026-12', in_bindarr: true, requested: false, ask: false,
      state: 'available', badge: BADGE },
    { ...NONE, kind: 'magazine', provider: 'name', foreign_id: WORD.toLowerCase(), title: WORD, poster: null, publisher: null,
      overview: null, issues: 0, have: 0, latest_issue: null, in_bindarr: false, requested: false, ask: true, state: 'none', badge: null },
  ],
  podcast: [
    { ...NONE, kind: 'podcast', provider: 'itunes', foreign_id: '990005', title: `${LONG}: Conversations`, author: BY, poster: WIDE,
      overview: ABOUT, genres: ['Society & Culture', 'Documentary'], episodes: 1234, explicit: true, have: 1234,
      in_audiobookshelf: true, item_id: 'made-up', requested: false, state: 'available', badge: BADGE },
    { ...NONE, kind: 'podcast', provider: 'itunes', foreign_id: '990006', title: WORD, author: BY, poster: null, overview: ABOUT,
      genres: ['Comedy'], episodes: 40, explicit: false, have: 0, in_audiobookshelf: false, item_id: null, requested: false,
      state: 'none', badge: null },
  ],
  person: [
    { kind: 'person', id: 990009, name: LONG_NAME, photo: TALL, known_for: 'Acting', known_titles: [LONG, WORD, `${LONG}: The Sequel`] },
  ],
};
const isStatus = (url) => url.pathname.endsWith('/api/auth/status');
const isSearch = (url) => url.pathname.endsWith('/api/search');
const isPlatforms = (url) => url.pathname.endsWith('/api/search/platforms');
const isPicture = (url) => Object.hasOwn(PICTURES, url.pathname);
const isKept = (url) => url.pathname.endsWith('/api/searches');
const isDiscover = (url) => url.pathname.endsWith('/api/discover');

// Everything that runs off the screen or out of its box, outermost first.
function findFaults() {
  const width = document.documentElement.clientWidth;
  const found = [];
  const wide = document.documentElement.scrollWidth;
  if (wide > width + 1) found.push(`the page is ${wide}px wide`);
  const styles = new Map();
  const css = (e) => {
    if (!styles.has(e)) styles.set(e, getComputedStyle(e));
    return styles.get(e);
  };
  const say = (e) => {
    const words = (e.getAttribute('aria-label') || e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 50);
    return `${e.tagName.toLowerCase()}${words ? ` “${words}”` : ''}`;
  };
  const px = (n) => Math.round(n);
  // Read only by screen readers.
  const unseen = (s) => s.clip === 'rect(0px, 0px, 0px, 0px)' || s.clipPath === 'inset(50%)';
  // Made to scroll sideways.
  const sideways = (e) => e.tagName === 'PRE' || e.classList.contains('poster-row') || e.classList.contains('overflow-x-auto')
    || e.classList.contains('overflow-x-scroll');
  // Its own words: text right in it, or in a link, span or <strong> within it.
  const ownWords = (e) => [...e.childNodes].some((n) => (n.nodeType === Node.TEXT_NODE && n.textContent.trim())
    || (n.nodeType === Node.ELEMENT_NODE && css(n).display === 'inline' && n.textContent.trim()));
  const reported = new Set();
  for (const e of document.body.querySelectorAll('*')) {
    const s = css(e);
    if (s.display === 'contents' || s.visibility === 'hidden' || unseen(s) || e.closest('[inert]')) continue;
    const b = e.getBoundingClientRect();
    if (!b.width || !b.height) continue;
    let under = false;
    let box = null;
    for (let up = e.parentElement; up && up !== document.body; up = up.parentElement) {
      if (reported.has(up)) under = true;
      if (!box && css(up).overflowX !== 'visible') box = up;
    }
    if (under || (box && unseen(css(box)))) continue;
    let fault = null;
    if (box) {
      const c = box.getBoundingClientRect();
      const left = c.left + (parseFloat(css(box).borderLeftWidth) || 0);
      const right = c.right - (parseFloat(css(box).borderRightWidth) || 0);
      if (!sideways(box) && css(box).textOverflow !== 'ellipsis' && (b.right > right + 1 || b.left < left - 1)) {
        fault = `${say(e)} is cut off by its box (it spans ${px(b.left)}–${px(b.right)}px, the box ${px(left)}–${px(right)}px)`;
      }
    } else if (b.right > width + 1 || b.left < -1) {
      // Parked off the screen until it's wanted (a skip link): not seen.
      const parked = (s.position === 'fixed' || s.position === 'absolute') && (b.right <= 0 || b.left >= width);
      if (!parked) fault = `${say(e)} runs past the screen (it spans ${px(b.left)}–${px(b.right)}px of ${width})`;
    }
    if (!fault && s.display !== 'inline' && !e.matches('input, textarea, select, option, svg, svg *') && ownWords(e)) {
      if (s.overflowX === 'visible' && e.scrollWidth > e.clientWidth + 1) {
        fault = `the words in ${say(e)} run out of it (${e.scrollWidth}px in ${e.clientWidth}px)`;
      } else if (s.overflowY === 'visible' && e.scrollHeight > e.clientHeight + 2) {
        fault = `the words in ${say(e)} run out of its bottom (${e.scrollHeight}px in ${e.clientHeight}px)`;
      } else if (e.matches('button, a.btn, a.btn-quiet, a.btn-card, a.btn-danger') && s.overflowX === 'visible') {
        // Words that reach into a button's own padding, up to its border, don't
        // make it scroll, so measure where they sit (its words, not an icon).
        const from = b.left + e.clientLeft + (parseFloat(s.paddingLeft) || 0);
        const to = b.left + e.clientLeft + e.clientWidth - (parseFloat(s.paddingRight) || 0);
        let [lo, hi] = [Infinity, -Infinity];
        const walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
        for (let n = walk.nextNode(); n; n = walk.nextNode()) {
          if (!n.textContent.trim() || unseen(css(n.parentElement))) continue;
          const words = document.createRange();
          words.selectNodeContents(n);
          for (const r of words.getClientRects()) {
            if (r.width) [lo, hi] = [Math.min(lo, r.left), Math.max(hi, r.right)];
          }
        }
        if (lo < from - 1 || hi > to + 1) {
          fault = `the words in ${say(e)} reach its edge (they span ${px(lo)}–${px(hi)}px, its inside ${px(from)}–${px(to)}px)`;
        }
      }
    }
    if (fault) {
      reported.add(e);
      found.push(fault);
    }
  }
  // Covers and pictures keep their own shape however tall their card grows.
  for (const e of document.body.querySelectorAll('*')) {
    const s = css(e);
    const b = e.getBoundingClientRect();
    if (!b.width || !b.height || s.visibility === 'hidden') continue;
    const set = /^([\d.]+)\s*\/\s*([\d.]+)$/.exec(s.aspectRatio);
    let shape = set ? Number(set[1]) / Number(set[2]) : null;
    if (!shape && e.tagName === 'IMG' && s.objectFit === 'fill' && e.naturalWidth && e.naturalHeight) {
      shape = e.naturalWidth / e.naturalHeight;
    }
    if (shape && Math.abs(b.width / b.height - shape) / shape > 0.04) {
      found.push(`${say(e)} is drawn ${px(b.width)}×${px(b.height)}px, out of its shape (${set ? s.aspectRatio : 'its picture'})`);
    } else if (!shape && e.tagName === 'IMG' && b.height > b.width * 1.6) {
      // A cover is 2:3 at its tallest; one far taller was stretched with its card.
      found.push(`${say(e)} is drawn ${px(b.width)}×${px(b.height)}px, taller than a cover`);
    }
  }
  return found;
}

async function signIn(page, who) {
  const r = await page.request.post('/api/auth/login', { data: { username: who.name, password: who.pass } });
  expect(r.ok(), `signing in as ${who.name}`).toBeTruthy();
}

// Drawn: loaded, fonts in, in the language asked for, and nothing still
// loading (no pulsing grey shapes, nothing busy).
async function settled(page, lang, where, problems) {
  await page.waitForLoadState('load');
  await page.evaluate(() => document.fonts.ready);
  try {
    await page.waitForFunction((want) => document.documentElement.lang === want
      && !document.querySelector('[class*="animate-pulse"], [aria-busy="true"]'), lang, { timeout: 10_000 });
  } catch {
    problems.push(`${where}: still loading (or not in ${lang}) after 10 s`);
  }
  // Pictures in or given up on.
  await page.evaluate(() => Promise.all([...document.images].map((i) => (i.complete ? null
    : new Promise((done) => { i.addEventListener('load', done); i.addEventListener('error', done); setTimeout(done, 3000); })))));
  await page.waitForTimeout(300);
}

async function check(page, lang, where, problems) {
  await settled(page, lang, where, problems);
  for (const p of await page.evaluate(findFaults)) problems.push(`${where}: ${p}`);
}

// The account menu, and the phone menu where there is one.
async function menus(page, lang, label, problems) {
  await page.goto('/');
  await settled(page, lang, `${label} /`, problems);
  const account = page.locator('header [aria-haspopup="menu"]').last();
  if (await account.isVisible()) {
    await account.click();
    await page.waitForTimeout(300);
    await check(page, lang, `${label} account menu`, problems);
    await page.keyboard.press('Escape');
  }
  const opener = page.locator('[data-menu-opener]');
  if (await opener.isVisible()) {
    await opener.click();
    await page.waitForTimeout(400);
    await check(page, lang, `${label} phone menu`, problems);
    await page.keyboard.press('Escape');
  }
}

// The made-up results, kinds and pictures, for this page only.
async function madeUp(page) {
  await page.route(isStatus, async (route) => {
    const real = await route.fetch();
    await route.fulfill({ response: real, json: { ...(await real.json()), kinds: Object.keys(MADE_UP) } });
  });
  await page.route(isSearch, (route) => route.fulfill({ json: MADE_UP[new URL(route.request().url()).searchParams.get('kind')] || [] }));
  await page.route(isPlatforms, (route) => route.fulfill({ json: [{ slug: 'e2e', name: MADE_UP.game[0].platform_name }] }));
  await page.route(isPicture, (route) => route.fulfill({
    contentType: 'image/png', body: Buffer.from(PICTURES[new URL(route.request().url()).pathname], 'base64') }));
}

// Search for every kind together, then each kind on its own, opening a
// problem report where a card has one.
async function searches(page, lang, label, problems) {
  const words = OWN_WORDS || 'harbor';
  if (!OWN_WORDS) await madeUp(page);
  try {
    await page.goto('/search');
    await settled(page, lang, `${label} /search`, problems);
    await page.locator('main input[data-search-box]').fill(words);
    await page.waitForTimeout(1200);
    await check(page, lang, `${label} /search “${words}”`, problems);
    const chips = page.locator('main [role=group] button[aria-pressed]');
    const count = await chips.count();
    for (let i = 1; i < count; i += 1) {
      const chip = chips.nth(i);
      const name = (await chip.textContent()).trim();
      await chip.click();
      await page.waitForTimeout(1200);
      await check(page, lang, `${label} /search “${words}” in ${name}`, problems);
      const report = page.locator('main li button').filter({ hasText: new RegExp(`^${PLACES[lang][2]}$`) }).first();
      if (await report.count()) {
        await report.click();
        await page.waitForTimeout(400);
        await check(page, lang, `${label} /search “${words}” in ${name}, report open`, problems);
      }
      await chip.click();
    }
  } finally {
    for (const match of [isStatus, isSearch, isPlatforms, isPicture]) await page.unroute(match);
  }
}

// Discover with made-up rows of every kind it shows (buttons under narrow
// posters), each tab in turn.
async function discover(page, lang, label, problems) {
  if (OWN_WORDS) return;
  await madeUp(page);
  await page.route(isDiscover, (route) => {
    const asked = new URL(route.request().url()).searchParams;
    const [kind, which] = [asked.get('kind'), asked.get('row')];
    return route.fulfill({ json: { ready: true, off: false,
      rows: [{ id: `${which}-${kind}`, title: `${LONG} (${which})`, items: MADE_UP[kind] || [] }] } });
  });
  try {
    await page.goto('/');
    await check(page, lang, `${label} / with made-up rows`, problems);
    const tabs = page.locator('main [role=tab]');
    const count = await tabs.count();
    for (let i = 1; i < count; i += 1) {
      const name = (await tabs.nth(i).textContent()).trim();
      await tabs.nth(i).click();
      await page.waitForTimeout(800);
      await check(page, lang, `${label} / with made-up rows, ${name}`, problems);
    }
  } finally {
    for (const match of [isStatus, isSearch, isPlatforms, isPicture, isDiscover]) await page.unroute(match);
  }
}

// Put back after each test, even one that ran out of time.
let undo = [];
test.afterEach(async () => {
  for (const step of undo.reverse()) await step().catch((e) => console.log(`putting back: ${e.message}`));
  undo = [];
});

// This test's member: a new one with its own password, removed after (one
// left by a stopped run goes first), or the copy's own (E2E_MEMBER).
async function member(playwright, baseURL) {
  if (OWN_MEMBER) return OWN_MEMBER;
  const admin = await playwright.request.newContext({ baseURL });
  undo.push(() => admin.dispose());
  const r = await admin.post('/api/auth/login', { data: { username: ADMIN.name, password: ADMIN.pass } });
  expect(r.ok(), `signing in as ${ADMIN.name}`).toBeTruthy();
  const pass = `e2e-${randomBytes(12).toString('hex')}`;
  const data = { username: MADE_MEMBER, password: pass, display_name: LONG_NAME, must_change_password: false };
  let made = await admin.post('/api/users', { data });
  if (made.status() === 409) {
    const left = (await (await admin.get('/api/users')).json()).find((u) => u.username === MADE_MEMBER);
    expect(left?.display_name, `${MADE_MEMBER} is there already and isn't this check's`).toBe(LONG_NAME);
    expect((await admin.delete(`/api/users/${left.id}`)).ok(), `removing the old ${MADE_MEMBER}`).toBeTruthy();
    made = await admin.post('/api/users', { data });
  }
  expect(made.status(), `making ${MADE_MEMBER}`).toBe(201);
  const { id } = await made.json();
  undo.push(async () => expect((await admin.delete(`/api/users/${id}`)).ok(), `removing ${MADE_MEMBER}`).toBeTruthy());
  return { name: MADE_MEMBER, pass };
}

function report(problems) {
  if (problems.length) console.log(problems.join('\n'));
  expect(problems, problems.join('\n')).toEqual([]);
}

for (const lang of LANGS) {
  const [language, region] = PLACES[lang];

  test(`nothing runs off the screen, signed out, ${lang}`, async ({ page }) => {
    test.setTimeout(3 * 60_000);
    await page.addInitScript((l) => localStorage.setItem('requestarr-language', l), lang);
    const problems = [];
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('/');
      await check(page, lang, `signed out ${lang} ${width}px /`, problems);
    }
    report(problems);
  });

  for (const role of ['member', 'admin']) {
    test(`nothing runs off the screen, ${role}, ${lang}`, async ({ page, playwright, baseURL }) => {
      test.setTimeout(12 * 60_000);
      const who = role === 'admin' ? ADMIN : await member(playwright, baseURL);
      // Searching keeps nothing in the person's recent searches.
      await page.route(isKept, (route) => (route.request().method() === 'POST' ? route.fulfill({ status: 204 }) : route.fallback()));
      await signIn(page, who);
      const was = await (await page.request.get('/api/account/place')).json();
      undo.push(async () => {
        const back = await page.request.put('/api/account/place', { data: { language: was.language ?? null, region: was.region ?? null } });
        expect(back.ok(), 'putting the language back').toBeTruthy();
      });
      const r = await page.request.put('/api/account/place', { data: { language, region } });
      expect(r.ok(), `language ${language}`).toBeTruthy();
      const problems = [];
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 900 });
        const label = `${lang} ${width}px`;
        for (const path of role === 'admin' ? ADMIN_PAGES : MEMBER_PAGES) {
          await page.goto(path);
          await check(page, lang, `${label} ${path}`, problems);
        }
        await menus(page, lang, label, problems);
        await searches(page, lang, label, problems);
        await discover(page, lang, label, problems);
      }
      report(problems);
    });
  }
}
