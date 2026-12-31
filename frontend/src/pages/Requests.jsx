import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import EditRequest from '../components/EditRequest.jsx';
import { ReportProblem } from '../components/ReportProblem.jsx';
import { BetterCopy } from '../components/BetterCopy.jsx';
import { betterNotice, episodeWords } from '../better.js';
import StatusBadge, { BadgeProgress } from '../components/StatusBadge.jsx';
import PlayLink from '../components/PlayLink.jsx';
import { badgeOf, liveIds, liveRow, useLive } from '../badges.js';
import { titlePath } from '../kinds.js';
import { requestLooking } from '../looking.js';
import { needsMatch, statusWords, unlistedLines, webLink } from '../unlisted.js';
import { KIND_NAMES, SHOW, SORT, WHOSE, countLine, formatWords, minePath, savedView, saveView } from '../myRequests.js';
import { useRights } from '../setUp.js';
import { ASKED_NOTICE, idsOf, markFree, unmarkFree } from '../freeUp.js';
import { N, labels, t, tp } from '../i18n.js';
import When from '../components/When.jsx';
import { Spinner } from '../components/Searching.jsx';
import { LoadingLines } from '../components/PageStates.jsx';
import { imageSrc } from '../pictures.js';
import { readable } from '../channels.js';
import { SubtitlesSummary } from '../components/Subtitles.jsx';
import { useSubtitlesOn } from '../subtitles.js';

export const STATUS_LABEL = labels({
  pending: N('Waiting for approval'),
  approved: N('Approved, being found'),
  downloading: N('Downloading'),
  declined: N('Declined'),
  available: N('Ready'),
  failed: N("Approved, but couldn't be sent"),
  // Radarr or Sonarr no longer has it; the red line under it says which.
  removed: N('Removed'),
  // Nobody needed it any more, so an admin freed up its space.
  freed: N('Freed up'),
});

export function what(r) {
  // A podcast its own label marks explicit says so, in words.
  const words = r.explicit ? `${whatOnly(r)} · ${t('Explicit')}` : whatOnly(r);
  return r.is_4k ? t('{what}, in 4K', { what: words }) : words;
}

function whatOnly(r) {
  if (r.kind === 'tv') {
    if (r.along) return t('{title}, Watch as you go', { title: r.title });
    if (r.episodes && r.episodes.length) return `${r.title}, ${episodeWords(r.episodes, r.episodes_missing)}`;
    const seasons = r.seasons.length;
    return tp(seasons, '{title}, season {seasons}', '{title}, seasons {seasons}', { title: r.title, seasons: r.seasons.join(', ') });
  }
  if (r.kind === 'book') {
    const formats = formatWords(r.formats || []);
    if (r.author) {
      return formats
        ? t('{title} by {author} ({formats})', { title: r.title, author: r.author, formats })
        : t('{title} by {author}', { title: r.title, author: r.author });
    }
    return formats ? `${r.title} (${formats})` : r.title;
  }
  if (r.kind === 'game') return `${r.title} (${r.platform_name || r.platform})`;
  if (['comic', 'manga', 'magazine', 'podcast', 'youtube', 'subtitles'].includes(r.kind)) return r.note ? `${r.title} (${r.note})` : r.title;
  if (r.kind === 'music' && r.author) return t('{title} by {author}', { title: r.title, author: r.author });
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

export function RequestRow({ r, children, extra, showUser = false, subtitles = null }) {
  const to = titlePath(r);
  // Album covers are square.
  const shape = r.kind === 'music' ? 'aspect-square' : 'aspect-[2/3]';
  const poster = r.poster ? (
    <img src={imageSrc(r.poster)} alt="" loading="lazy" className={`${shape} w-10 shrink-0 rounded-sm object-cover`} />
  ) : (
    <div className={`${shape} w-10 shrink-0 rounded-sm bg-zinc-800`} aria-hidden="true" />
  );
  const badge = badgeOf(r);
  const who = showUser && r.user
    ? r.followers && r.followers.length
      ? t('{user}, also {others}', { user: r.user, others: r.followers.join(', ') })
      : r.user
    : null;
  return (
    <li className={`${ROW_GRID} ${ROW_LINE}`}>
      <div className={ROW_PICTURE}>
        {to ? <Link to={to} aria-label={t('Open {title}', { title: r.title })} className="block">{poster}</Link> : poster}
      </div>
      <div className="min-w-0">
        <div className="line-clamp-2 font-medium">{to ? <Link to={to} className="hover:underline">{what(r)}</Link> : what(r)}</div>
        {needsMatch(r) && <span className="mt-1 inline-block rounded-sm bg-zinc-800 px-2 py-0.5 text-xs text-amber-300">{t('Not listed')}</span>}
        {r.redo && (
          <div className="mt-1 text-xs text-zinc-400">
            <span className="mr-1 inline-block rounded-sm bg-zinc-800 px-2 py-0.5 text-amber-300">{t('Better copy')}</span>
            {r.redo.label}{r.redo.note ? `: ${r.redo.note}` : ''}
          </div>
        )}
        {unlistedLines(r).map(([label, words]) => (
          <div key={label} className="mt-1 text-xs wrap-anywhere whitespace-pre-line text-zinc-400">
            {label}: {webLink(words)
              ? <a href={webLink(words)} target="_blank" rel="noopener noreferrer" className="text-amber-300 underline">{words}</a>
              : words}
          </div>
        ))}
        {r.channel && (
          <div className="mt-1 text-xs wrap-anywhere text-zinc-400">
            {t('Channel')}: <a href={r.channel} target="_blank" rel="noopener noreferrer" className="text-amber-300 underline"><bdi>{readable(r.channel)}</bdi></a>
          </div>
        )}
        {r.made_by && (
          <div className="mt-1 text-xs text-zinc-400">
            {showUser && r.user
              ? t('{name} asked for it for {user}.', { name: r.made_by, user: r.user })
              : t('{name} asked for it for you.', { name: r.made_by })}
          </div>
        )}
        {r.along && <div className="mt-1 text-xs text-zinc-400">{r.along.line}</div>}
        {requestLooking(r).map((line) => <div key={line} className="mt-1 text-xs text-zinc-400">{line}</div>)}
        {r.kind === 'subtitles' && r.subtitles?.bazarr_made === false && ['pending', 'failed'].includes(r.status) && (
          <div className="mt-1 text-xs text-amber-300">
            {t("Bazarr didn't make these subtitles: someone put the file there. Approving lets Bazarr replace or sync it.")}
          </div>
        )}
        {r.error && <div className="mt-1 text-xs text-red-400">{r.error}</div>}
        <SubtitlesSummary info={subtitles} className="mt-1" />
        <BadgeProgress badge={badge} className="mt-2 max-w-xs" />
        <PlayLink play={r.play} title={r.title} className="mt-2" />
      </div>
      <div className={ROW_META}>
        <span className={ROW_WHO}>
          {who && <span className="@3xl:block">{who}</span>}
          {who && <Dot />}
          <When at={r.created_at} />
        </span>
        <Dot />
        <span className={ROW_STATUS}>
          {/* A book nobody has matched yet says so in words; everything else has its badge. */}
          {r.status === 'pending' && needsMatch(r) ? statusWords(r, STATUS_LABEL) : <StatusBadge kind={r.kind} badge={badge} className="align-middle" />}
          {r.status === 'available' && r.available_at && <> <When at={r.available_at} /></>}
          {r.decline_reason && ` · ${r.decline_reason}`}
          {r.following && ` · ${t("You'll be told too")}`}
        </span>
      </div>
      {/* Buttons: one size (h-10 w-36), on the right, the same gaps in every list. */}
      {children && <div className={ROW_BUTTONS}>{children}</div>}
      {extra && <div className="col-span-full mt-2">{extra}</div>}
    </li>
  );
}

export default function Requests({ me = null }) {
  const rights = useRights();
  const [saved, setView] = useState(savedView);
  // Everyone's only for those who may see it (a saved choice can outlive a role change).
  const view = useMemo(
    () => (rights.see_others || saved.whose !== 'everyone' ? saved : { ...saved, whose: 'mine' }),
    [saved, rights.see_others],
  );
  const everyone = view.whose === 'everyone';
  const [page, setPage] = useState(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState(null);
  const [reporting, setReporting] = useState(null);
  const [editing, setEditing] = useState(null);
  const [bettering, setBettering] = useState(null);
  const [notice, setNotice] = useState(null);
  // Only the answer to the newest question is shown, so a quick change of
  // filter can't be overwritten by a slower, older answer.
  const asked = useRef(0);
  // Badges move while the page is open (downloads, approvals): /api/live.
  const live = useLive(liveIds(page && page.requests));
  const rows = page && page.requests.map((r) => liveRow(r, live));
  const filtered = view.show !== 'all' || !!view.kind;
  // Subtitle languages of the movies and shows here that are on the
  // server, read after the list (Bazarr never holds the page up).
  const subtitlesOn = useSubtitlesOn();
  const [subs, setSubs] = useState({});
  const subIds = (page?.requests || [])
    .filter((r) => ['movie', 'tv'].includes(r.kind) && ['available', 'downloading'].includes(r.status))
    .map((r) => r.id)
    .slice(0, 100)
    .join(',');
  useEffect(() => {
    if (!subtitlesOn || !subIds) return undefined;
    let live = true;
    api('/subtitles/requests', { method: 'POST', body: { ids: subIds.split(',').map(Number) } })
      .then((got) => live && setSubs(got || {}))
      .catch(() => live && setSubs({}));
    return () => {
      live = false;
    };
  }, [subtitlesOn, subIds]);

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
      setNotice(t("You won't be told about {title} any more.", { title: r.title }));
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  // No longer needed: on its admins' list until one frees it up or keeps it.
  const noLongerNeeded = async (r) => {
    setError(null);
    try {
      if (r.free_up.mine) {
        await unmarkFree(r.free_up.mine);
        setNotice(t('Taken back: {title} stays.', { title: r.title }));
      } else {
        await markFree(r.kind, idsOf(r));
        setNotice(t(ASKED_NOTICE));
      }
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
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-2xl font-semibold leading-tight">{everyone ? t("Everyone's requests") : t('My requests')}</h1>
        {rights.see_others && (
          <label className="text-sm text-zinc-400">
            {t('Whose')}
            <select className="field mt-1" value={view.whose} onChange={(e) => choose({ whose: e.target.value })}>
              {WHOSE.map(([k, label]) => <option key={k} value={k}>{t(label)}</option>)}
            </select>
          </label>
        )}
      </div>
      <div className="card">
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
        {page && page.all > 0 && (
          <div className="mb-3 grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] items-end gap-3 sm:max-w-2xl">
            <label className="text-sm text-zinc-400">
              {t('Show')}
              <select className="field mt-1" value={view.show} onChange={(e) => choose({ show: e.target.value })}>
                {SHOW.map(([k, label]) => <option key={k} value={k}>{t(label)}</option>)}
              </select>
            </label>
            {kinds.length > 1 || view.kind ? (
              <label className="text-sm text-zinc-400">
                {t('Kind')}
                <select className="field mt-1" value={view.kind} onChange={(e) => choose({ kind: e.target.value })}>
                  <option value="">{t('All kinds')}</option>
                  {kinds.map((k) => <option key={k} value={k}>{KIND_NAMES[k]}</option>)}
                </select>
              </label>
            ) : null}
            <label className="text-sm text-zinc-400">
              {t('Sort')}
              <select className="field mt-1" value={view.sort} onChange={(e) => choose({ sort: e.target.value })}>
                {SORT.map(([k, label]) => <option key={k} value={k}>{t(label)}</option>)}
              </select>
            </label>
          </div>
        )}
        {!page && !error && <LoadingLines count={4} />}
        {page && page.all > 0 && <p aria-live="polite" className="text-sm text-zinc-400">{countLine(page, filtered)}</p>}
        {page && page.all === 0 && (
          <p className="text-sm text-zinc-400">{everyone ? t('Nobody has requested anything yet.') : t("You haven't requested anything yet.")}</p>
        )}
        {page && page.all > 0 && page.total === 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <p className="text-sm text-zinc-400">{t('Nothing matches.')}</p>
            <button className="btn-quiet h-10" onClick={() => choose({ show: 'all', kind: '' })}>{t('Show all')}</button>
          </div>
        )}
        <ul className="@container">
          {rows && rows.map((r) => {
            // Everyone's requests: other people's are only to look at.
            const own = !everyone || !me || r.user_id === me.id || r.following;
            return (
            <RequestRow key={r.id} r={r} showUser={everyone} subtitles={subs[String(r.id)]}
              extra={(reporting === r.id && (
                <ReportProblem kind={r.kind} title={r.title} target={{ request_id: r.id }} tvdbId={r.tvdb_id}
                  onCancel={() => setReporting(null)}
                  onDone={() => { setReporting(null); setNotice(t('Thanks. An admin will look at it.')); }} />
              )) || (editing === r.id && (
                <EditRequest r={r} onCancel={() => setEditing(null)}
                  onDone={() => { setEditing(null); setNotice(t('Changed {title}.', { title: r.title })); load(); }} />
              )) || (bettering === r.id && (
                <BetterCopy kind={r.kind} title={r.title} tmdbId={r.tmdb_id} tvdbId={r.tvdb_id}
                  onCancel={() => setBettering(null)}
                  onDone={(got) => { setBettering(null); setNotice(betterNotice(got)); load(); }} />
              ))}>
              {own && (<>
              {r.editable && r.kind === 'tv' && r.status === 'pending' && editing !== r.id && (
                <button className="btn-quiet h-10 w-36"
                  aria-label={r.episodes?.length
                    ? t('Change the episodes of {title}', { title: r.title })
                    : t('Change the seasons of {title}', { title: r.title })}
                  onClick={() => { setEditing(r.id); setReporting(null); setNotice(null); }}>
                  {r.episodes?.length ? t('Change episodes') : t('Change seasons')}
                </button>
              )}
              {r.status === 'pending' && !r.following && <button className="btn-quiet h-10 w-36" onClick={() => cancel(r)}>{t('Cancel')}</button>}
              {r.following && ['pending', 'approved', 'downloading', 'failed'].includes(r.status) && (
                <button className="btn-quiet h-10 w-36" aria-label={t('Stop alerts for {title}', { title: r.title })} onClick={() => stopFollowing(r)}>
                  {t('Stop alerts')}
                </button>
              )}
              {rights.better && r.status === 'available' && !r.redo && ['movie', 'tv'].includes(r.kind) && bettering !== r.id && (
                <button className="btn-quiet h-10 w-36" aria-label={t('Get a better copy of {title}', { title: r.title })}
                  onClick={() => { setBettering(r.id); setReporting(null); setNotice(null); }}>
                  {t('Better copy')}
                </button>
              )}
              {r.free_up?.can && !r.redo && (
                <button className="btn-quiet h-10 w-36"
                  aria-label={r.free_up.mine
                    ? t('Undo no longer needed for {name}', { name: r.title })
                    : t('{name} is no longer needed', { name: r.title })}
                  onClick={() => noLongerNeeded(r)}>
                  {r.free_up.mine ? t('Still needed') : t('No longer needed')}
                </button>
              )}
              {rights.report && !['youtube', 'subtitles'].includes(r.kind) && (['available', 'downloading'].includes(r.status) || badgeOf(r)?.stage === 'attention') && reporting !== r.id && !r.redo && (
                <button className="btn-quiet h-10 w-36" onClick={() => { setReporting(r.id); setBettering(null); setNotice(null); }}>
                  {t('Report a problem')}
                </button>
              )}
              </>)}
            </RequestRow>
          );
          })}
        </ul>
        {rows && rows.length < page.total && (
          <button className="btn-quiet mt-3 inline-flex h-10 items-center gap-2" disabled={more} aria-busy={more} onClick={showMore}>
            {more && <Spinner />}
            {t('Show more ({n} left)', { n: page.total - rows.length })}
          </button>
        )}
      </div>
    </div>
  );
}
