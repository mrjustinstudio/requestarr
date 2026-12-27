// Comics come from ComicVine, through Bindarr. A series run (ComicVine's
// "volume"), a story arc or one issue is one request and counts as one comic.
import { localDate } from './kinds.js';

export const COMIC_STATE = { available: 'On the server', downloading: 'Downloading', requested: 'Requested', none: 'Not here yet' };
export const REQUEST_WORD = { run: 'Request run', arc: 'Request arc', issue: 'Request' };

export const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

export const askable = (x) => x.state === 'none' || Boolean(x.joinable);

export function comicBody(item) {
  return { kind: 'comic', provider: 'comicvine', foreign_id: item.target };
}

// What asking for a run or an arc means, before it's asked for.
export function comicQuestion(item) {
  const missing = item.missing ?? (item.issue_count != null ? item.issue_count - (item.have || 0) : null);
  const count = missing > 0 ? plural(missing, 'issue') : 'every issue';
  if (item.scope === 'run') return `Request ${count} of ${item.title}, and new ones as they come out? It counts as one comic.`;
  return `Request ${count} of ${item.title}? It counts as one comic.`;
}

export function coverDate(iso) {
  if (!iso) return null;
  return localDate(iso).toLocaleDateString(undefined, { month: 'short', year: 'numeric' });
}

// "2012 · Image · 54 issues"
export function runLine(run) {
  const parts = [run.year, run.publisher, run.issue_count ? plural(run.issue_count, 'issue') : null];
  return parts.filter(Boolean).join(' · ');
}

export function haveLine(page) {
  if (!page.issue_count) return null;
  return `${page.have || 0} of ${page.issue_count} on the server`;
}

// "#1 Chapter One" in its own run's list; the whole title elsewhere.
export function issueLabel(issue, inRun) {
  if (!inRun || !issue.number) return issue.title;
  return issue.name ? `#${issue.number} ${issue.name}` : `#${issue.number}`;
}

export function lifeLine(p) {
  if (p.born_year && p.death_year) return `${p.born_year}–${p.death_year}`;
  if (p.born_year) return `Born ${p.born_year}`;
  return null;
}
