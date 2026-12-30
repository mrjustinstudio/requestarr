// Comics come from ComicVine, through Bindarr. A series run (ComicVine's
// "volume"), a story arc or one issue is one request and counts as one comic.
import { N, dateLocale, labels, t, tp } from './i18n.js';
import { localDate } from './dates.js';

export const COMIC_STATE = labels({ available: N('On the server'), downloading: N('Downloading'), requested: N('Requested'), none: N('Not here yet') });
export const REQUEST_WORD = labels({ run: N('Request run'), arc: N('Request arc'), issue: N('Request') });

export const issueCount = (n) => tp(n, '{n} issue', '{n} issues');

export const askable = (x) => x.state === 'none' || Boolean(x.joinable);

export function comicBody(item) {
  return { kind: 'comic', provider: 'comicvine', foreign_id: item.target };
}

// What asking for a run or an arc means, before it's asked for.
export function comicQuestion(item) {
  const missing = item.missing ?? (item.issue_count != null ? item.issue_count - (item.have || 0) : null);
  const title = item.title;
  if (item.scope === 'run') {
    return missing > 0
      ? tp(missing, 'Request {n} issue of {title}, and new ones as they come out? It counts as one comic.', 'Request {n} issues of {title}, and new ones as they come out? It counts as one comic.', { title })
      : t('Request every issue of {title}, and new ones as they come out? It counts as one comic.', { title });
  }
  return missing > 0
    ? tp(missing, 'Request {n} issue of {title}? It counts as one comic.', 'Request {n} issues of {title}? It counts as one comic.', { title })
    : t('Request every issue of {title}? It counts as one comic.', { title });
}

export function coverDate(iso) {
  if (!iso) return null;
  return localDate(iso).toLocaleDateString(dateLocale(), { month: 'short', year: 'numeric' });
}

// "2012 · Image · 54 issues"
export function runLine(run) {
  const parts = [run.year, run.publisher, run.issue_count ? issueCount(run.issue_count) : null];
  return parts.filter(Boolean).join(' · ');
}

export function haveLine(page) {
  if (!page.issue_count) return null;
  return t('{have} of {count} on the server', { have: page.have || 0, count: page.issue_count });
}

// "#1 Chapter One" in its own run's list; the whole title elsewhere.
export function issueLabel(issue, inRun) {
  if (!inRun || !issue.number) return issue.title;
  return issue.name ? `#${issue.number} ${issue.name}` : `#${issue.number}`;
}

export function lifeLine(p) {
  if (p.born_year && p.death_year) return `${p.born_year}–${p.death_year}`;
  if (p.born_year) return t('Born {year}', { year: p.born_year });
  return null;
}
