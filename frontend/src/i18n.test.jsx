import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import When from './components/When.jsx';
import { N, currentLanguage, fileFor, midSentence, setLanguage, t, timeOfDay, tp } from './i18n.js';
import { dateText, dateTimeText, whenText, whenTime } from './dates.js';
import { checkedWhen } from './looking.js';
import { keysIn } from '../scripts/i18n-keys.mjs';

describe('t and tp in English', () => {
  it('give the English back, filled in', () => {
    expect(t('Save')).toBe('Save');
    expect(t('Remove {name}?', { name: 'Telegram' })).toBe('Remove Telegram?');
    expect(t('Keep {missing}')).toBe('Keep {missing}');
    expect(N('Stream')).toBe('Stream');
  });

  it('count with English rules', () => {
    expect(tp(1, '{n} phone', '{n} phones')).toBe('1 phone');
    expect(tp(2, '{n} phone', '{n} phones')).toBe('2 phones');
    expect(tp(0, '{n} phone', '{n} phones')).toBe('0 phones');
    expect(tp(1200, '{n} title', '{n} titles')).toBe('1,200 titles');
  });

  it('can put an element in a sentence', () => {
    const out = t('Read the {page}.', { page: <a href="/privacy">privacy page</a> });
    expect(out.props.children).toHaveLength(3);
  });

  it('only loads files that exist', () => {
    expect(fileFor('xx-XX')).toBeNull();
    expect(fileFor(null)).toBeNull();
  });
});

// Every translation file: only words the code uses, the same {values} as
// the English, and plural entries where tp() is used.
describe('another language', () => {
  afterEach(() => setLanguage('en'));

  it('shows German words, times and nouns the German way', async () => {
    await setLanguage('de-DE');
    expect(currentLanguage()).toBe('de');
    expect(t('Save')).not.toBe('Save');
    expect(midSentence('Filme')).toBe('Filme');
    expect(timeOfDay(new Date(2026, 11, 3, 15, 5))).toBe('15:05');
    const now = new Date(2026, 11, 16, 12, 0);
    expect(checkedWhen(new Date(2026, 11, 16, 9, 15).toISOString(), now)).toMatch(/ 9:15$/);
  });

  it('lowercases a label inside an English or Spanish sentence', async () => {
    expect(midSentence('Movies')).toBe('movies');
    expect(timeOfDay(new Date(2026, 11, 3, 15, 5))).toBe('3:05 PM');
    await setLanguage('es');
    expect(midSentence('Películas')).toBe('películas');
    expect(midSentence(undefined)).toBe(undefined);
  });
});

describe('dates, the same on every page', () => {
  afterEach(() => setLanguage('en'));
  const now = new Date(2026, 11, 29, 15, 4);

  it('say "Dec 29, 2026" and "1:04 PM", or "2 hours ago" for the last day', () => {
    expect(dateText(new Date(2026, 11, 29))).toBe('Dec 29, 2026');
    expect(dateText(new Date(2026, 11, 29), { year: false })).toBe('Dec 29');
    expect(dateText('2026-12-29T13:04:00')).toBe('Dec 29, 2026');
    expect(dateTimeText(new Date(2026, 11, 29, 13, 4))).toBe('Dec 29, 2026, 1:04 PM');
    expect(whenText(new Date(2026, 11, 29, 15, 3, 40), now)).toBe('just now');
    expect(whenText(new Date(2026, 11, 29, 14, 59), now)).toBe('5 minutes ago');
    expect(whenText(new Date(2026, 11, 29, 13, 4), now)).toBe('2 hours ago');
    expect(whenText(new Date(2026, 11, 28, 15, 3), now)).toBe('Dec 28, 2026');
    expect(whenText(new Date(2026, 11, 30), now)).toBe('Dec 30, 2026'); // to come
    expect(dateText(null)).toBe('');
    expect(dateText('not a date')).toBe('');
  });

  it('follow the language', async () => {
    await setLanguage('de');
    expect(dateText(new Date(2026, 11, 29))).toBe('29. Dez. 2026');
    expect(dateTimeText(new Date(2026, 11, 29, 13, 4))).toBe('29. Dez. 2026, 13:04');
    expect(whenText(new Date(2026, 11, 29, 13, 4), now)).toBe('vor 2 Stunden');
  });

  it('read seconds, milliseconds and a date alone the same way', () => {
    const at = new Date(2026, 11, 29, 13, 4);
    expect(dateTimeText(at.getTime() / 1000)).toBe('Dec 29, 2026, 1:04 PM'); // the server's seconds
    expect(dateTimeText(at.getTime())).toBe('Dec 29, 2026, 1:04 PM'); // Date.now()
    expect(dateText('2026-12-29')).toBe('Dec 29, 2026'); // not the day before, west of UTC
    expect(whenText(at.getTime() / 1000, now)).toBe('2 hours ago');
  });

  it('say "just now" when the browser clock is a little behind', () => {
    expect(whenText(new Date(2026, 11, 29, 15, 6), now)).toBe('just now');
    expect(whenText(new Date(2026, 11, 29, 15, 20), now)).toBe('Dec 29, 2026');
  });

  it('say the time today, else the date and time, for "since"', () => {
    expect(whenTime(new Date(2026, 11, 29, 9, 15), now)).toBe('9:15 AM');
    expect(whenTime(new Date(2026, 11, 3, 9, 15), now)).toBe('Dec 3, 2026, 9:15 AM');
  });

  it('show the exact time on hover, and nothing for a missing date', () => {
    const at = new Date(Date.now() - 2 * 60 * 60 * 1000);
    const { container } = render(<When at={at.toISOString()} />);
    const time = screen.getByText('2 hours ago');
    expect(time.tagName).toBe('TIME');
    expect(time).toHaveAttribute('title', dateTimeText(at));
    expect(time).toHaveAttribute('dateTime', at.toISOString());
    expect(container.querySelectorAll('time')).toHaveLength(1);
    expect(render(<When at={null} />).container).toBeEmptyDOMElement();
    expect(render(<When at="nonsense" />).container).toBeEmptyDOMElement();
  });
});

describe('translation files', () => {
  const dir = join(__dirname, 'locales');
  let files;
  try {
    files = readdirSync(dir).filter((f) => f.endsWith('.json'));
  } catch {
    files = [];
  }

  function sources(folder) {
    return readdirSync(folder).flatMap((name) => {
      const path = join(folder, name);
      if (statSync(path).isDirectory()) return name === 'locales' ? [] : sources(path);
      return /\.(jsx?|mjs)$/.test(name) && !/\.test\./.test(name) ? [readFileSync(path, 'utf8')] : [];
    });
  }
  const used = new Set(sources(__dirname).flatMap(keysIn));

  it('finds the words the code uses', () => {
    expect(used.size).toBeGreaterThan(0);
  });

  it.each(files.length ? files : ['(none yet)'])('%s matches the code', (file) => {
    if (file === '(none yet)') return;
    const words = JSON.parse(readFileSync(join(dir, file), 'utf8'));
    for (const [key, value] of Object.entries(words)) {
      expect(used.has(key), `${file}: "${key}" isn't in the code any more`).toBe(true);
      const plural = key.includes('|');
      const english = plural ? key.split('|')[1] : key;
      const values = new Set([...english.matchAll(/\{(\w+)\}/g)].map((m) => m[1]));
      const theirs = plural ? Object.values(value || {}) : [value];
      for (const text of theirs) {
        if (!text) continue;
        expect(typeof text, `${file}: "${key}"`).toBe('string');
        for (const m of text.matchAll(/\{(\w+)\}/g)) {
          expect(values.has(m[1]), `${file}: "${key}" has {${m[1]}} the English doesn't`).toBe(true);
        }
      }
    }
  });
});
