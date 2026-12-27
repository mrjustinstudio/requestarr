import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import { ReportProblem } from '../components/ReportProblem.jsx';
import { titlePath } from '../kinds.js';
import { requestLooking } from '../looking.js';
import { needsMatch, statusWords, unlistedLines, webLink } from '../unlisted.js';
import { KIND_NAMES, SHOW, SORT, countLine, minePath, savedView, saveView } from '../myRequests.js';

export const STATUS_LABEL = {
  pending: 'Waiting for approval',
  approved: 'Approved, being found',
  downloading: 'Downloading',
  declined: 'Declined',
  available: 'Ready',
  failed: "Approved, but couldn't be sent",
  // Radarr or Sonarr no longer has it; the red line under it says which.
  removed: 'Removed',
};

const FORMAT_LABEL = { ebook: 'ebook', audiobook: 'audiobook' };

export function what(r) {
  if (r.kind === 'tv') {
    const s = r.seasons.length === 1 ? `season ${r.seasons[0]}` : `seasons ${r.seasons.join(', ')}`;
    return `${r.title}, ${s}`;
  }
  if (r.kind === 'book') {
    const by = r.author ? ` by ${r.author}` : '';
    const formats = (r.formats || []).map((f) => FORMAT_LABEL[f] || f).join(' and ');
    return formats ? `${r.title}${by} (${formats})` : `${r.title}${by}`;
  }
  if (r.kind === 'game') return `${r.title} (${r.platform_name || r.platform})`;
  if (r.kind === 'comic') return r.note ? `${r.title} (${r.note})` : r.title;
  return r.year ? `${r.title} (${r.year})` : r.title;
}

// How a request row is laid out, shared with Approvals' grouped rows.
// It follows the list's own width (the <ul> is an @container), so the open
// or folded sidebar counts. Narrow: the picture, then the title, one line
// of who, when and where it stands, and the buttons under them. From 576 px
// of list the buttons sit on the right. From 768 px of list (a window of
// about 1,100 px, or 940 px with the sidebar folded) each request is one
// line in columns: picture, title, who and when, where it stands, buttons
// (two buttons' width, so the columns line up from row to row).
export const ROW_LINE = 'border-t border-zinc-800 py-3 first:border-t-0';
export const ROW_GRID =
  'grid grid-cols-[2.5rem_minmax(0,1fr)] items-start gap-x-3 gap-y-1 @xl:grid-cols-[2.5rem_minmax(0,1fr)_auto] ' +
  '@3xl:grid-cols-[2.5rem_minmax(0,3fr)_minmax(0,2fr)_minmax(0,2fr)_18.5rem] @3xl:items-center @3xl:gap-x-4';
// The picture's cell, the cell holding the two middle columns (one line on
// phones), each of those columns, and the buttons' cell.
export const ROW_PICTURE = 'row-span-2 @3xl:row-span-1';
export const ROW_META = 'col-start-2 text-xs text-zinc-500 @3xl:contents';
export const ROW_WHO = '@3xl:col-start-3 @3xl:row-start-1 @3xl:text-sm';
export const ROW_STATUS = '@3xl:col-start-4 @3xl:row-start-1 @3xl:text-sm @3xl:text-zinc-300';
export const ROW_BUTTONS =
  'col-span-2 mt-1 flex flex-col gap-2 @xl:col-span-1 @xl:col-start-3 @xl:row-span-2 @xl:row-start-1 @xl:mt-0 @xl:items-end ' +
  '@3xl:col-start-5 @3xl:row-span-1 @3xl:flex-row @3xl:flex-wrap @3xl:justify-end';

// " · " between the parts on phones; gone when the parts are columns.
export function Dot() {
  return <span className="@3xl:hidden"> · </span>;
}

export function RequestRow({ r, children, extra, showUser = false }) {
  const to = titlePath(r);
  const poster = r.poster ? (
    <img src={r.poster} alt="" loading="lazy" className="aspect-[2/3] w-10 shrink-0 rounded-sm object-cover" />
  ) : (
    <div className="aspect-[2/3] w-10 shrink-0 rounded-sm bg-zinc-800" aria-hidden="true" />
  );
  const who = showUser && r.user ? `${r.user}${r.followers && r.followers.length ? `, also ${r.followers.join(', ')}` : ''}` : null;
  return (
    <li className={`${ROW_GRID} ${ROW_LINE}`}>
      <div className={ROW_PICTURE}>
        {to ? <Link to={to} aria-label={`Open ${r.title}`} className="block">{poster}</Link> : poster}
      </div>
      <div className="min-w-0">
        <div className="line-clamp-2 font-medium">{to ? <Link to={to} className="hover:underline">{what(r)}</Link> : what(r)}</div>
        {needsMatch(r) && <span className="mt-1 inline-block rounded-sm bg-zinc-800 px-2 py-0.5 text-xs text-amber-300">Not listed</span>}
        {unlistedLines(r).map(([label, words]) => (
          <div key={label} className="mt-1 text-xs wrap-anywhere whitespace-pre-line text-zinc-400">
            {label}: {webLink(words)
              ? <a href={webLink(words)} target="_blank" rel="noopener noreferrer" className="text-amber-300 hover:underline">{words}</a>
              : words}
          </div>
        ))}
        {requestLooking(r).map((line) => <div key={line} className="mt-1 text-xs text-zinc-400">{line}</div>)}
        {r.error && <div className="mt-1 text-xs text-red-400">{r.error}</div>}
      </div>
      <div className={ROW_META}>
        <span className={ROW_WHO}>
          {who && <span className="@3xl:block">{who}</span>}
          {who && <Dot />}
          {new Date(r.created_at).toLocaleDateString()}
        </span>
        <Dot />
        <span className={ROW_STATUS}>
          {statusWords(r, STATUS_LABEL)}
          {r.status === 'available' && r.available_at && ` ${new Date(r.available_at).toLocaleDateString()}`}
          {r.decline_reason && ` · ${r.decline_reason}`}
          {r.following && " · You'll be told too"}
        </span>
      </div>
      {/* Buttons: one size (h-10 w-36), on the right, the same gaps in every list. */}
      {children && <div className={ROW_BUTTONS}>{children}</div>}
      {extra && <div className="col-span-full mt-2">{extra}</div>}
    </li>
  );
}

export default function Requests() {
  const [view, setView] = useState(savedView);
  const [page, setPage] = useState(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState(null);
  const [reporting, setReporting] = useState(null);
  const [notice, setNotice] = useState(null);
  // Only the answer to the newest question is shown, so a quick change of
  // filter can't be overwritten by a slower, older answer.
  const asked = useRef(0);
  const rows = page && page.requests;
  const filtered = view.show !== 'all' || !!view.kind;

  const load = useCallback(async () => {
    const mine = ++asked.current;
    try {
      const out = await api(minePath(view));
      if (mine !== asked.current) return;
      setPage(out);
      setError(null);
    } catch (err) {
      if (mine === asked.current) setError(err.message);
    }
  }, [view]);

  useEffect(() => {
    load();
  }, [load]);

  const choose = (change) => {
    const next = { ...view, ...change };
    setView(next);
    saveView(next);
    setReporting(null);
  };

  const showMore = async () => {
    const mine = asked.current;
    setMore(true);
    try {
      const out = await api(minePath(view, rows.length));
      if (mine === asked.current) setPage((p) => ({ ...out, requests: [...p.requests, ...out.requests] }));
    } catch (err) {
      setError(err.message);
    } finally {
      setMore(false);
    }
  };

  // The kinds you have; one you picked stays listed even when none are left.
  const kinds = page ? page.kinds.filter((k) => KIND_NAMES[k]) : [];
  if (view.kind && !kinds.includes(view.kind)) kinds.push(view.kind);

  const stopFollowing = async (r) => {
    try {
      await api(`/requests/${r.id}/follow`, { method: 'DELETE' });
      setNotice(`You won't be told about ${r.title} any more.`);
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const cancel = async (r) => {
    try {
      await api(`/requests/${r.id}`, { method: 'DELETE' });
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <div className="card">
      <h2 className="mb-2 text-lg font-medium">My requests</h2>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {page && page.all > 0 && (
        <div className="mb-3 grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] items-end gap-3 sm:max-w-2xl">
          <label className="text-sm text-zinc-400">
            Show
            <select className="field mt-1" value={view.show} onChange={(e) => choose({ show: e.target.value })}>
              {SHOW.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
          </label>
          {kinds.length > 1 || view.kind ? (
            <label className="text-sm text-zinc-400">
              Kind
              <select className="field mt-1" value={view.kind} onChange={(e) => choose({ kind: e.target.value })}>
                <option value="">All kinds</option>
                {kinds.map((k) => <option key={k} value={k}>{KIND_NAMES[k]}</option>)}
              </select>
            </label>
          ) : null}
          <label className="text-sm text-zinc-400">
            Sort
            <select className="field mt-1" value={view.sort} onChange={(e) => choose({ sort: e.target.value })}>
              {SORT.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
          </label>
        </div>
      )}
      {page && page.all > 0 && <p aria-live="polite" className="text-sm text-zinc-400">{countLine(page, filtered)}</p>}
      {page && page.all === 0 && <p className="text-sm text-zinc-400">You haven't requested anything yet.</p>}
      {page && page.all > 0 && page.total === 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <p className="text-sm text-zinc-400">Nothing matches.</p>
          <button className="btn-quiet h-10" onClick={() => choose({ show: 'all', kind: '' })}>Show all</button>
        </div>
      )}
      <ul className="@container">
        {rows && rows.map((r) => (
          <RequestRow key={r.id} r={r}
            extra={reporting === r.id && (
              <ReportProblem kind={r.kind} title={r.title} target={{ request_id: r.id }} tvdbId={r.tvdb_id}
                onCancel={() => setReporting(null)}
                onDone={() => { setReporting(null); setNotice('Thanks. An admin will look at it.'); }} />
            )}>
            {r.status === 'pending' && !r.following && <button className="btn-quiet h-10 w-36" onClick={() => cancel(r)}>Cancel</button>}
            {r.following && ['pending', 'approved', 'downloading', 'failed'].includes(r.status) && (
              <button className="btn-quiet h-10 w-36" aria-label={`Stop alerts for ${r.title}`} onClick={() => stopFollowing(r)}>
                Stop alerts
              </button>
            )}
            {['available', 'downloading'].includes(r.status) && reporting !== r.id && (
              <button className="btn-quiet h-10 w-36" onClick={() => { setReporting(r.id); setNotice(null); }}>
                Report a problem
              </button>
            )}
          </RequestRow>
        ))}
      </ul>
      {rows && rows.length < page.total && (
        <button className="btn-quiet mt-3 h-10" disabled={more} onClick={showMore}>
          {more ? 'Loading…' : `Show more (${page.total - rows.length} left)`}
        </button>
      )}
    </div>
  );
}
