import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { api } from '../api.js';
import { comicPath, comicPersonPath, requestedNotice } from '../kinds.js';
import { NO_OPTIONS, optionsBody, optionsNotice } from '../requestOptions.js';
import PageActions from '../components/PageActions.jsx';
import {
  COMIC_STATE, REQUEST_WORD, askable, comicBody, comicQuestion, coverDate, haveLine, issueCount, issueLabel, lifeLine,
  runLine,
} from '../comics.js';
import { BackButton, BigPicture, Status } from './Title.jsx';
import { Bio } from './Person.jsx';
import { PosterGrid, PosterRow } from '../components/Posters.jsx';
import { PageFailed, TitleLoading } from '../components/PageStates.jsx';
import { t, tp } from '../i18n.js';
import { imageSrc } from '../pictures.js';

// Comics come from ComicVine, through Bindarr. A series run (ComicVine's
// "volume"), a story arc or one issue is one request and counts as one comic.


// Request (a run or an arc asks first), Notify me, or where it stands.
export function ComicAction({ item, busy, onRequest, className = 'h-10 w-36', card = false }) {
  const [confirming, setConfirming] = useState(false);
  const look = card ? 'btn-card' : 'btn';
  if (item.state === 'none') {
    const many = item.scope !== 'issue';
    if (confirming) {
      return (
        <div className="flex max-w-md flex-col gap-2 text-sm" role="group" aria-label={t('Confirm request')}>
          <span>{comicQuestion(item)}</span>
          <div className="flex flex-wrap gap-2">
            {/* Under a poster (card) they share its narrow width. */}
            <button className={`btn h-10 ${card ? 'poster-btn w-full' : ''}`} disabled={busy} onClick={() => { setConfirming(false); onRequest(item); }}>
              {t('Yes, request')}
            </button>
            <button className={`btn-quiet h-10 ${card ? 'poster-btn w-full' : ''}`} onClick={() => setConfirming(false)}>{t('Cancel')}</button>
          </div>
        </div>
      );
    }
    return (
      <button className={`${look} ${className}`} disabled={busy} aria-label={t('{action}: {title}', { action: REQUEST_WORD[item.scope], title: item.title })}
        onClick={() => (many ? setConfirming(true) : onRequest(item))}>
        {REQUEST_WORD[item.scope]}
      </button>
    );
  }
  if (item.joinable) {
    return (
      <button className={`${look} ${className}`} disabled={busy} aria-label={t('Notify me about {title}', { title: item.title })} onClick={() => onRequest(item)}>
        {t('Notify me')}
      </button>
    );
  }
  return <Status className={className}>{COMIC_STATE[item.state] || t('Requested')}</Status>;
}

function Cover({ src, title }) {
  if (src) return <img src={imageSrc(src)} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />;
  return (
    <div className="flex aspect-[2/3] w-full items-center justify-center overflow-hidden rounded-sm bg-zinc-800 p-2 text-center text-xs wrap-anywhere text-zinc-500" aria-hidden="true">
      {title}
    </div>
  );
}

function IssueCard({ issue, busy, onRequest, inRun }) {
  const label = issueLabel(issue, inRun);
  return (
    <li className="flex min-w-0 flex-col gap-1">
      <Link to={comicPath(issue.target)} className="group block">
        <Cover src={issue.poster} title={label} />
        <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={issue.title}>{label}</div>
      </Link>
      <div className="h-4 truncate text-xs leading-4 text-zinc-500">{coverDate(issue.cover_date) || ''}</div>
      <div className="mt-auto">
        <ComicAction item={issue} busy={busy} onRequest={onRequest} className="poster-btn h-10 w-full" card />
      </div>
    </li>
  );
}

function RunCard({ run, busy, onRequest }) {
  const did = [run.roles?.join(', '), run.by_person ? issueCount(run.by_person) : null].filter(Boolean).join(' · ');
  return (
    <li className="flex min-w-0 flex-col gap-1">
      <Link to={comicPath(run.target)} className="group block">
        <Cover src={run.poster} title={run.title} />
        <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={run.title}>{run.title}</div>
      </Link>
      <div className="h-4 truncate text-xs leading-4 text-zinc-500">{[run.year, run.publisher].filter(Boolean).join(' · ')}</div>
      <div className="h-4 truncate text-xs leading-4 text-zinc-500" title={did}>{did}</div>
      <div className="mt-auto">
        <ComicAction item={run} busy={busy} onRequest={onRequest} className="poster-btn h-10 w-full" card />
      </div>
    </li>
  );
}

// Who worked on it: a row of photos that scrolls sideways, each opening
// their page.
function Creators({ people, title }) {
  if (!people?.length) return null;
  return (
    <section aria-label={title}>
      <h2 className="mb-2 text-lg font-medium">{title}</h2>
      <PosterRow label={title} small>
        {people.map((p) => (
          <li key={p.id} className="min-w-0">
            <Link to={comicPersonPath(p.id)} className="group block">
              {p.photo ? (
                <img src={imageSrc(p.photo)} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />
              ) : (
                <div className="flex aspect-[2/3] w-full items-center justify-center rounded-sm bg-zinc-800 text-2xl text-zinc-600" aria-hidden="true">
                  {p.name.slice(0, 1)}
                </div>
              )}
              <div className="mt-1 line-clamp-2 text-sm leading-5 group-hover:underline">{p.name}</div>
            </Link>
            <div className="line-clamp-2 text-xs text-zinc-500">
              {p.roles?.length ? p.roles.join(', ') : p.count ? issueCount(p.count) : ''}
            </div>
          </li>
        ))}
      </PosterRow>
    </section>
  );
}

function OnlyMissing({ value, onChange }) {
  return (
    <label className="flex min-h-[44px] items-center gap-2 text-sm">
      <input type="checkbox" role="switch" checked={value} onChange={(e) => onChange(e.target.checked)} />
      {t('Only missing')}
    </label>
  );
}

function Credit({ url }) {
  return (
    <p className="text-xs text-zinc-500">
      {t('Comic details come from {site}, through Bindarr.', {
        site: (
          <a href={url || 'https://comicvine.gamespot.com/'} target="_blank" rel="noreferrer" className="underline hover:text-zinc-300">
            ComicVine
          </a>
        ),
      })}
    </p>
  );
}

function useComic(path) {
  const [page, setPage] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // Request options for the page's own Request (not the cards under it).
  const [picks, setPicks] = useState(NO_OPTIONS);
  const [people, setPeople] = useState(null);

  const load = useCallback(async () => {
    try {
      setPage(await api(path));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [path]);

  useEffect(() => {
    load();
  }, [load]);

  const request = async (item, chosen = NO_OPTIONS) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const req = await api('/requests', { method: 'POST', body: { ...comicBody(item), ...optionsBody(chosen) } });
      setNotice(optionsNotice(req, people || [], chosen) || requestedNotice(req));
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const options = { value: picks, onChange: setPicks, people, onPeople: setPeople };
  return { page, error, notice, busy, request, options };
}

// The page's own Request in one row with "…" (Request options, and Report
// a problem for an issue on the server).
function PageAction({ item, busy, request, options, report = false }) {
  return (
    <PageActions item={{ ...item, kind: 'comic' }} title={item.title} options={askable(item) ? options : null} report={report ? { ...item, kind: 'comic' } : null}>
      <ComicAction item={item} busy={busy} onRequest={(it) => request(it, options.value)} />
    </PageActions>
  );
}

function Waiting({ error, loading }) {
  return (
    <div className="space-y-4">
      <BackButton />
      {error ? <PageFailed message={error} /> : <TitleLoading tall label={loading} />}
    </div>
  );
}

function Notices({ error, notice }) {
  return (
    <>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
    </>
  );
}

function Header({ picture, alt, children, text }) {
  return (
    <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
      <div className="md:row-span-2">
        <BigPicture src={picture} alt={alt} />
      </div>
      <div className="min-w-0 space-y-2">{children}</div>
      <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
        <Bio text={text} />
      </div>
    </div>
  );
}

function IssueList({ title, issues, busy, onRequest, inRun }) {
  const [onlyMissing, setOnlyMissing] = useState(false);
  const shown = onlyMissing ? issues.filter(askable) : issues;
  return (
    <section aria-label={title}>
      <div className="mb-3 flex flex-wrap items-center gap-4">
        <h2 className="text-lg font-medium">
          {title} <span className="text-sm font-normal text-zinc-500">({issues.length})</span>
        </h2>
        <OnlyMissing value={onlyMissing} onChange={setOnlyMissing} />
      </div>
      {issues.length === 0 ? (
        <p className="text-sm text-zinc-500">{t('ComicVine lists no issues yet.')}</p>
      ) : shown.length === 0 ? (
        <p className="text-sm text-zinc-500">{t('Nothing missing here.')}</p>
      ) : (
        <PosterGrid>
          {shown.map((i) => (
            <IssueCard key={i.id} issue={i} busy={busy} onRequest={onRequest} inRun={inRun} />
          ))}
        </PosterGrid>
      )}
    </section>
  );
}

function RunPage({ id }) {
  const { page, error, notice, busy, request, options } = useComic(`/comic/run/${id}`);
  if (!page) return <Waiting error={error} loading={t('Loading the run…')} />;
  return (
    <article className="space-y-8">
      <BackButton />
      <Header picture={page.poster} alt={t('Cover of {title}', { title: page.title })} text={page.description || page.deck}>
        <h1 className="text-2xl font-semibold leading-tight">{page.title}</h1>
        <p className="text-sm text-zinc-400">{runLine(page)}</p>
        {haveLine(page) && <p className="text-sm text-zinc-400">{haveLine(page)}</p>}
        {page.followed && <p className="text-sm text-zinc-400">{t('Followed: new issues come on their own.')}</p>}
        <PageAction item={page} busy={busy} request={request} options={options} />
      </Header>
      <Notices error={error} notice={notice} />
      <Creators people={page.people} title={t('Creators')} />
      <IssueList title={t('Issues')} issues={page.issues} busy={busy} onRequest={request} inRun />
      <Credit url={page.site_url} />
    </article>
  );
}

function IssuePage({ id }) {
  const { page, error, notice, busy, request, options } = useComic(`/comic/issue/${id}`);
  if (!page) return <Waiting error={error} loading={t('Loading the issue…')} />;
  const run = page.run;
  const runLink = run && <Link to={comicPath(run.target)} className="text-amber-300 underline">{run.name}</Link>;
  return (
    <article className="space-y-8">
      <BackButton />
      <Header picture={page.poster} alt={t('Cover of {title}', { title: page.title })} text={page.description || page.deck}>
        <h1 className="text-2xl font-semibold leading-tight">{page.title}</h1>
        {coverDate(page.cover_date) && <p className="text-sm text-zinc-400">{coverDate(page.cover_date)}</p>}
        {run && (
          <p className="text-sm text-zinc-400">
            {run.followed
              ? t('Part of {run} (followed: new issues come on their own)', { run: runLink })
              : run.requested
                ? t('Part of {run} (the whole run is requested)', { run: runLink })
                : t('Part of {run}', { run: runLink })}
          </p>
        )}
        <PageAction item={page} busy={busy} request={request} options={options} report />
      </Header>
      <Notices error={error} notice={notice} />
      <Creators people={page.credits} title={t('Creators')} />
      {page.arcs?.length > 0 && (
        <section aria-label={t('Story arcs')}>
          <h2 className="mb-2 text-lg font-medium">{t('Story arcs')}</h2>
          <ul className="flex flex-wrap gap-2">
            {page.arcs.map((a) => (
              <li key={a.id}>
                <Link to={comicPath(a.target)} className="btn-quiet inline-flex min-h-11 items-center">{a.name}</Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <Credit url={page.site_url} />
    </article>
  );
}

function ArcPage({ id }) {
  const { page, error, notice, busy, request, options } = useComic(`/comic/arc/${id}`);
  if (!page) return <Waiting error={error} loading={t('Loading the story arc…')} />;
  const line = [t('Story arc'), page.publisher, page.issue_count ? issueCount(page.issue_count) : null].filter(Boolean).join(' · ');
  return (
    <article className="space-y-8">
      <BackButton />
      <Header picture={page.poster} alt={t('Picture for {title}', { title: page.title })} text={page.description || page.deck}>
        <h1 className="text-2xl font-semibold leading-tight">{page.title}</h1>
        <p className="text-sm text-zinc-400">{line}</p>
        {haveLine(page) && <p className="text-sm text-zinc-400">{haveLine(page)}</p>}
        <PageAction item={page} busy={busy} request={request} options={options} />
      </Header>
      <Notices error={error} notice={notice} />
      <IssueList title={t('Issues, in reading order')} issues={page.issues} busy={busy} onRequest={request} />
      <Credit url={page.site_url} />
    </article>
  );
}

function PersonPage({ id }) {
  const { page, error, notice, busy, request } = useComic(`/comic/person/${id}`);
  const [onlyMissing, setOnlyMissing] = useState(false);
  if (!page) return <Waiting error={error} loading={t('Loading their comics…')} />;
  const facts = [lifeLine(page), page.country, page.issue_count ? issueCount(page.issue_count) : null].filter(Boolean).join(' · ');
  const unsorted = page.groups.some((g) => g.role === 'More runs');
  return (
    <article className="space-y-8">
      <BackButton />
      <Header picture={page.photo} alt={t('Photo of {name}', { name: page.name })} text={page.bio || page.deck}>
        <h1 className="text-2xl font-semibold leading-tight">{page.name}</h1>
        {facts && <p className="text-sm text-zinc-400">{facts}</p>}
        <p className="text-sm text-zinc-400">{tp(page.total, '{n} series run', '{n} series runs')}</p>
      </Header>
      <Notices error={error} notice={notice} />
      {page.total === 0 ? (
        <p className="text-sm text-zinc-400">{t('ComicVine lists no series runs for {name}.', { name: page.name })}</p>
      ) : (
        <>
          <OnlyMissing value={onlyMissing} onChange={setOnlyMissing} />
          {page.groups.map((g) => {
            const shown = onlyMissing ? g.runs.filter(askable) : g.runs;
            return (
              <section key={g.role} aria-label={g.role}>
                <h2 className="mb-3 text-lg font-medium">
                  {g.role} <span className="text-sm font-normal text-zinc-500">({g.runs.length})</span>
                </h2>
                {shown.length === 0 ? (
                  <p className="text-sm text-zinc-500">{t('Nothing missing here.')}</p>
                ) : (
                  <PosterGrid>
                    {shown.map((r) => (
                      <RunCard key={r.id} run={r} busy={busy} onRequest={request} />
                    ))}
                  </PosterGrid>
                )}
              </section>
            );
          })}
          {unsorted && (
            <p className="text-xs text-zinc-500">
              {t("ComicVine gives someone's role issue by issue, so only their busiest runs are sorted by role.")}
            </p>
          )}
        </>
      )}
      <Credit url={page.site_url} />
    </article>
  );
}

const PAGES = { run: RunPage, issue: IssuePage, arc: ArcPage, person: PersonPage };

export default function ComicPage() {
  const { scope, id } = useParams();
  const Page = PAGES[scope];
  if (!Page || !/^\d+$/.test(id || '')) {
    return (
      <div className="space-y-4">
        <BackButton />
        <p className="text-sm text-zinc-400">{t("That comic page doesn't exist.")}</p>
      </div>
    );
  }
  return <Page key={`${scope}-${id}`} id={id} />;
}
