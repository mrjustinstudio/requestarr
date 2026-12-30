import { dateLocale, t, timeOfDay, tp } from './i18n.js';

// Dates, the same on every page (DESIGN-RULES A2.4).
// "Dec 29, 2026" and "1:04 PM" in the person's language and the browser's
// time zone. ``value`` is an ISO string, a date alone ("2026-12-29"), a
// Date, or a number: seconds since 1970 (what the server sends), or
// milliseconds when it's too big to be seconds (Date.now()).

// "1964-09-02" as a local date (new Date() would read it as UTC midnight
// and can show the day before).
export function localDate(iso) {
  const [y, m, d] = String(iso).split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

const DATE_ALONE = /^\d{4}-\d{2}-\d{2}$/;
const SECONDS_UNTIL = 1e11; // the year 5138 in seconds; 1973 in milliseconds

export function asDate(value) {
  if (value instanceof Date) return value;
  if (typeof value === 'number') return new Date(value < SECONDS_UNTIL ? value * 1000 : value);
  if (typeof value === 'string' && DATE_ALONE.test(value)) return localDate(value);
  return new Date(value);
}

// "Dec 29, 2026"; ``year: false`` gives "Dec 29".
export function dateText(value, { year = true } = {}) {
  const at = asDate(value);
  if (value === null || value === undefined || Number.isNaN(at.getTime())) return '';
  return at.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric', ...(year ? { year: 'numeric' } : {}) });
}

// "Dec 29, 2026, 1:04 PM": the exact moment.
export function dateTimeText(value) {
  const at = asDate(value);
  if (value === null || value === undefined || Number.isNaN(at.getTime())) return '';
  return t('{date}, {time}', { date: dateText(at), time: timeOfDay(at) });
}

// A browser clock a little behind the server's still says "just now".
const CLOCK_SLACK_MINUTES = 5;

// Newer than a day: "just now", "5 minutes ago", "2 hours ago"; older (or
// to come): the date. Shown by <When>, with the exact time on hover.
export function whenText(value, now = new Date()) {
  const at = asDate(value);
  if (value === null || value === undefined || Number.isNaN(at.getTime())) return '';
  const minutes = Math.floor((now - at) / 60000);
  if (minutes < -CLOCK_SLACK_MINUTES || minutes >= 24 * 60) return dateText(at);
  if (minutes < 1) return t('just now');
  if (minutes < 60) return tp(minutes, '{n} minute ago', '{n} minutes ago');
  const hours = Math.floor(minutes / 60);
  return tp(hours, '{n} hour ago', '{n} hours ago');
}

// When something started, for "since …": the time today, else the date
// and time ("Dec 29, 2026, 1:04 PM").
export function whenTime(value, now = new Date()) {
  const at = asDate(value);
  if (value === null || value === undefined || Number.isNaN(at.getTime())) return '';
  return at.toDateString() === now.toDateString() ? timeOfDay(at) : dateTimeText(at);
}
