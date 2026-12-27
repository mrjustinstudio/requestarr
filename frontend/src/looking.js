// Books nobody has found a copy of yet: Bindarr looks again by itself, and the
// server passes on when it last did. Nothing is listed unless it will look
// again, so these words never promise more than that.

const NAME = { ebook: 'Ebook', audiobook: 'Audiobook' };

// "today at 9:15 am", "yesterday at 11:40 pm", "Dec 3 at 9:15 am".
export function checkedWhen(iso, now = new Date()) {
  const at = new Date(iso);
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((midnight(now) - midnight(at)) / 86400000);
  const day =
    days === 0 ? 'today' : days === 1 ? 'yesterday' : at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  const hour = at.getHours();
  const minute = String(at.getMinutes()).padStart(2, '0');
  return `${day} at ${hour % 12 || 12}:${minute} ${hour < 12 ? 'am' : 'pm'}`;
}

// One line for each format still being looked for. ``named`` says which
// format each is about, when there could be two.
export function lookingLines(searches, named, now) {
  return (searches || []).map((s) => {
    let text;
    if (!s.last_searched_at) text = 'Waiting for its first check. After that it keeps checking by itself.';
    else {
      const then = s.misses > 0 ? 'No copy has turned up yet, and it keeps checking by itself.' : 'It keeps checking by itself.';
      text = `Still looking. Last checked ${checkedWhen(s.last_searched_at, now)}. ${then}`;
    }
    return named ? `${NAME[s.format]}: ${text[0].toLowerCase()}${text.slice(1)}` : text;
  });
}

// The lines for a request: each format its own when both were asked for.
export function requestLooking(r, now) {
  return lookingLines(r.searches, (r.formats || []).length > 1, now);
}
