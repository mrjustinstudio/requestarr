import { N, labels, midSentence, t, timeOfDay } from './i18n.js';
import { dateTimeText } from './dates.js';

// Books nobody has found a copy of yet: Bindarr looks again by itself, and the
// server passes on when it last did. Nothing is listed unless it will look
// again, so these words never promise more than that.

const NAME = labels({ ebook: N('Ebook'), audiobook: N('Audiobook') });

// "today at 9:15 AM", "yesterday at 11:40 PM", else "Dec 3, 2026, 9:15 AM".
export function checkedWhen(iso, now = new Date()) {
  const at = new Date(iso);
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((midnight(now) - midnight(at)) / 86400000);
  const time = timeOfDay(at);
  if (days === 0) return t('today at {time}', { time });
  if (days === 1) return t('yesterday at {time}', { time });
  return dateTimeText(at);
}

// One line for each format still being looked for. ``named`` says which
// format each is about, when there could be two.
export function lookingLines(searches, named, now) {
  return (searches || []).map((s) => {
    let text;
    if (!s.last_searched_at) text = t('Waiting for its first check. After that it keeps checking by itself.');
    else {
      const when = checkedWhen(s.last_searched_at, now);
      text = s.misses > 0
        ? t('Still looking. Last checked {when}. No copy has turned up yet, and it keeps checking by itself.', { when })
        : t('Still looking. Last checked {when}. It keeps checking by itself.', { when });
    }
    return named ? t('{format}: {line}', { format: NAME[s.format], line: `${midSentence(text[0])}${text.slice(1)}` }) : text;
  });
}

// The lines for a request: each format its own when both were asked for.
export function requestLooking(r, now) {
  return lookingLines(r.searches, (r.formats || []).length > 1, now);
}
