import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import ExternalLink from 'lucide-react/icons/external-link';
import Music from 'lucide-react/icons/music';
import { api } from '../api.js';
import { requestedNotice, titlePath } from '../kinds.js';
import { GROUP_NAME, albumState, albumsNotice, askable, missing } from '../music.js';
import MoreMenu from '../components/MoreMenu.jsx';
import MusicAction from '../components/MusicAction.jsx';
import { MusicNotSetUp, MusicTrouble } from '../components/MusicStates.jsx';
import { GreySquares, TitleLoading } from '../components/PageStates.jsx';
import RequestOptions from '../components/RequestOptions.jsx';
import { NO_OPTIONS, optionsBody, optionsNotice, optionsOffered, pickedName } from '../requestOptions.js';
import { PosterGrid } from '../components/Posters.jsx';
import { useReadyKinds, useRights } from '../setUp.js';
import { useToast } from '../toasts.js';
import { useFocusLater } from '../focusLater.js';
import { BackButton, BigPicture, Status } from './Title.jsx';
import { Bio } from './Person.jsx';
import { N, t, tp } from '../i18n.js';
import { imageSrc } from '../pictures.js';

// A quiet button in the row of actions.
const QUIET = 'btn-quiet flex h-10 items-center gap-2 px-3';
// The Request options box, for moving focus into it.
const OPTIONS_BOX = 'music-request-options';

// Request all gets the albums on the page, or those and the ones the
// artist puts out from now on (Lidarr watches for them). Shown with t().
const WHICH = [
  [false, N('All albums')],
  [true, N('All albums and new ones')],
];

function Cover({ album }) {
  return album.poster ? (
    <img src={imageSrc(album.poster)} alt="" loading="lazy" className="aspect-square w-full rounded-sm object-cover" />
  ) : (
    <div className="flex aspect-square w-full items-center justify-center rounded-sm bg-zinc-800 p-2 text-center text-xs text-zinc-500" aria-hidden="true">
      {album.title}
    </div>
  );
}

// One album: the cover and title open its page; the bottom is Request,
// Notify me or where it stands. While selecting, the cover and title tick
// it instead (when nobody has asked for it yet).
function AlbumCard({ album, busy, onRequest, selecting, checked, onToggle }) {
  const line = [album.year, album.state === 'partial' ? albumState(album) : null].filter(Boolean).join(' · ');
  if (selecting) {
    const can = missing(album);
    return (
      <li className="flex min-w-0 flex-col gap-1">
        <label className={`relative block ${can ? 'cursor-pointer' : 'cursor-not-allowed'}`}>
          <div className={`rounded-sm ${checked ? 'ring-2 ring-amber-400' : ''} ${can ? '' : 'opacity-40'}`}>
            <Cover album={album} />
          </div>
          <input id={`pick-${album.foreign_id}`} type="checkbox" className="absolute left-1.5 top-1.5 h-6 w-6 accent-amber-500" checked={checked}
            disabled={!can || busy} onChange={() => onToggle(album)} aria-label={t('Select {title}', { title: album.title })} />
          <div className="mt-1 line-clamp-2 h-10 text-sm leading-5" title={album.title}>{album.title}</div>
        </label>
        <div className="h-4 truncate text-xs leading-4 text-zinc-500">{line}</div>
        <div className="mt-auto">
          <Status className="h-10 w-full">{can ? (checked ? t('Selected') : t('Not here yet')) : album.mine || album.joinable ? t('Requested') : albumState(album)}</Status>
        </div>
      </li>
    );
  }
  return (
    <li className="flex min-w-0 flex-col gap-1">
      <Link id={`album-${album.foreign_id}`} to={titlePath(album)} className="group block">
        <Cover album={album} />
        <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={album.title}>{album.title}</div>
      </Link>
      <div className="h-4 truncate text-xs leading-4 text-zinc-500">{line}</div>
      <div className="mt-auto">
        <MusicAction item={album} busy={busy} onRequest={onRequest} className="poster-btn h-10 w-full" />
      </div>
    </li>
  );
}

// Request all asks first, inline (design rule A4.3): which albums (all, or
// all and new ones), then Yes or Cancel. Esc cancels too.
function ConfirmAll({ artist, count, newToo, onNewToo, busy, onYes, onCancel }) {
  const first = useRef(null);
  useEffect(() => {
    first.current?.focus();
  }, []);
  return (
    <div role="group" aria-label={t('Request all of {name}', { name: artist })} className="card max-w-xl space-y-3"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onCancel();
      }}>
      <p className="font-medium">
        {newToo
          ? tp(count, 'Request {n} album by {artist}, and new ones as they come out?', 'Request {n} albums by {artist}, and new ones as they come out?', { artist })
          : tp(count, 'Request {n} album by {artist}?', 'Request {n} albums by {artist}?', { artist })}
      </p>
      <div role="radiogroup" aria-label={t('What Request all gets')} className="flex flex-wrap gap-2 text-sm">
        {WHICH.map(([value, words]) => (
          <label key={words} className={`flex min-h-10 cursor-pointer items-center gap-2 rounded-md border px-3 ${newToo === value ? 'border-amber-400' : 'border-zinc-700'}`}>
            <input ref={newToo === value ? first : null} type="radio" name="which-albums" className="accent-amber-400" checked={newToo === value}
              disabled={busy} onChange={() => onNewToo(value)} />
            {t(words)}
          </label>
        ))}
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn h-10" disabled={busy} onClick={onYes}>{t('Yes, request {n}', { n: count })}</button>
        <button type="button" className="btn-quiet h-10" onClick={onCancel}>{t('Cancel')}</button>
      </div>
    </div>
  );
}

// Nothing to show: a small picture, what goes here, and the way on.
function Empty({ children, action }) {
  return (
    <div className="flex max-w-xl flex-col items-start gap-3 py-4">
      <Music size={32} strokeWidth={1.5} aria-hidden="true" className="text-zinc-500" />
      <p className="text-sm text-zinc-400">{children}</p>
      {action}
    </div>
  );
}

function Details({ id, canSetUp }) {
  const ready = useReadyKinds().includes('music');
  const rights = useRights();
  const toast = useToast();
  const [page, setPage] = useState(null);
  const [failed, setFailed] = useState(null);
  const [tries, setTries] = useState(0);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [newToo, setNewToo] = useState(false);
  const [onlyMissing, setOnlyMissing] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState(() => new Set());
  // Request options for the albums asked for here, from the "…" menu.
  const [showOptions, setShowOptions] = useState(false);
  const [options, setOptions] = useState(NO_OPTIONS);
  const [people, setPeople] = useState(null);
  // Where focus goes when what had it goes away.
  const focusLater = useFocusLater();
  const heading = useRef(null);
  const allButton = useRef(null);
  const selectButton = useRef(null);
  const brainz = useRef(null);
  const moreButton = useRef(null);
  const backToRow = () => focusLater(selectButton, allButton, brainz);

  const path = `/music/artist/${encodeURIComponent(id)}`;
  useEffect(() => {
    if (!ready) return undefined;
    let live = true;
    api(path).then((p) => live && setPage(p), (err) => live && setFailed(err));
    return () => {
      live = false;
    };
  }, [path, ready, tries]);

  // Esc leaves Select.
  useEffect(() => {
    if (!selecting) return undefined;
    const esc = (e) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      setSelecting(false);
      setPicked(new Set());
      focusLater(selectButton, allButton, brainz);
    };
    document.addEventListener('keydown', esc);
    return () => document.removeEventListener('keydown', esc);
  }, [selecting, focusLater]);

  // Ask, say how it went in a toast (``bad``: saved, but Lidarr didn't take
  // it, kept until closed), then show where each album stands now (if that
  // fails, the page keeps what it showed). The picks go back to "for me".
  const act = async (fn) => {
    setBusy(true);
    try {
      const { text, bad } = await fn();
      if (bad) toast.failed(text);
      else toast.done(text);
      setShowOptions(false);
      setOptions(NO_OPTIONS);
      setPage(await api(path).catch(() => page));
    } catch (err) {
      toast.failed(err.message);
    } finally {
      setBusy(false);
    }
  };

  const requestOne = (album) =>
    act(async () => {
      const req = await api('/requests', { method: 'POST', body: { kind: 'music', foreign_id: album.foreign_id, ...optionsBody(options) } });
      // Its button turns into where it stands: focus goes to its title.
      focusLater(`album-${album.foreign_id}`);
      const bad = req.status === 'failed';
      return { text: (!bad && optionsNotice(req, people || [], options)) || requestedNotice(req), bad };
    });

  // Every album on the page (``list`` left out), or the ones picked.
  const askFor = async (list) => {
    const out = await api('/requests/music', {
      method: 'POST',
      body: { artist_id: id, ...(list ? { albums: list.map((a) => a.foreign_id) } : {}), new_albums: newToo, ...optionsBody(options) },
    });
    return { text: albumsNotice(out, pickedName(people, options)), bad: out.requests.some((r) => r.status === 'failed') };
  };

  const stopSelecting = () => {
    setSelecting(false);
    setPicked(new Set());
    backToRow();
  };

  const toggle = (album) =>
    setPicked((was) => {
      const next = new Set(was);
      if (next.has(album.foreign_id)) next.delete(album.foreign_id);
      else next.add(album.foreign_id);
      return next;
    });

  if (!page) {
    const retry = () => {
      setFailed(null);
      setTries((n) => n + 1);
      focusLater(heading);
    };
    return (
      <div className="space-y-4">
        <BackButton />
        {!ready ? <MusicNotSetUp canSetUp={canSetUp} />
          : failed ? <MusicTrouble what="artist" failed={failed} path={path} onRetry={retry} />
            : <TitleLoading label={t('Loading the artist')}><GreySquares /></TitleLoading>}
      </div>
    );
  }
  const all = page.groups.flatMap((g) => g.albums);
  // Request all asks for what's missing and joins what others asked for.
  const count = all.filter(askable).length;
  const firstMissing = all.find(missing);
  const shown = (list) => (onlyMissing ? list.filter(askable) : list);
  const groups = page.groups.filter((g) => shown(g.albums).length > 0);
  const chosen = all.filter((a) => picked.has(a.foreign_id) && missing(a));
  const facts = [page.disambiguation, (page.genres || []).join(', ')].filter(Boolean);
  const requestChosen = () =>
    act(async () => {
      const said = await askFor(chosen);
      stopSelecting();
      return said;
    });
  const requestAll = () => {
    setConfirming(false);
    focusLater(allButton, selectButton, brainz);
    act(() => askFor(null));
  };
  const cancelAll = () => {
    setConfirming(false);
    focusLater(allButton);
  };
  // The "…" menu: what's used less often.
  const offered = count > 0 && optionsOffered(rights, 'music');
  const more = [
    offered && !showOptions && {
      label: t('Request options…'),
      onSelect: () => {
        setShowOptions(true);
        focusLater(OPTIONS_BOX);
      },
    },
    offered && showOptions && {
      label: t('Hide request options'),
      onSelect: () => {
        setShowOptions(false);
        setOptions(NO_OPTIONS);
      },
    },
  ].filter(Boolean);
  return (
    <article className="space-y-8">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={page.poster} alt={t('Photo of {name}', { name: page.title })} square />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 ref={heading} tabIndex={-1} className="text-2xl font-semibold leading-tight">{page.title}</h1>
          {facts.length > 0 && <p className="text-sm text-zinc-400">{facts.join(' · ')}</p>}
          <p className="text-sm text-zinc-400">
            {tp(page.album_count, '{n} album', '{n} albums')}
            {page.missing > 0 && ` · ${tp(page.missing, '{n} not on the server', '{n} not on the server')}`}
          </p>
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          {/* One row: the main action, quiet ones, then the "…" menu. */}
          {!selecting && (
            <div className="flex flex-wrap items-center gap-2">
              {count > 0 && (
                <button ref={allButton} type="button" className="btn h-10" disabled={busy} aria-expanded={confirming}
                  onClick={() => setConfirming((was) => !was)}>
                  {t('Request all')} ({count})
                </button>
              )}
              {firstMissing && (
                <button ref={selectButton} type="button" className={QUIET} disabled={busy}
                  onClick={() => {
                    setSelecting(true);
                    setConfirming(false);
                    focusLater(`pick-${firstMissing.foreign_id}`);
                  }}>
                  {t('Select')}
                </button>
              )}
              <a ref={brainz} className={QUIET} href={`https://musicbrainz.org/artist/${encodeURIComponent(id)}`} target="_blank" rel="noreferrer"
                aria-label={t('{title} on MusicBrainz', { title: page.title })}>
                MusicBrainz
                <ExternalLink size={20} aria-hidden="true" className="text-zinc-400" />
              </a>
              <MoreMenu ref={moreButton} label={t('More for {title}', { title: page.title })} items={more} />
            </div>
          )}
          {confirming && !selecting && count > 0 && (
            <ConfirmAll artist={page.title} count={count} newToo={newToo} onNewToo={setNewToo} busy={busy}
              onYes={requestAll} onCancel={cancelAll} />
          )}
          {count > 0 && (
            <RequestOptions boxId={OPTIONS_BOX} item={{ kind: 'music' }} value={options} onChange={setOptions} people={people} onPeople={setPeople}
              open={showOptions} onClose={() => {
                setShowOptions(false);
                focusLater(moreButton);
              }} />
          )}
          <Bio text={page.overview} />
        </div>
      </div>
      {page.note && <p className="text-sm text-amber-300">{page.note}</p>}
      {page.album_count === 0 ? (
        !page.note && (
          <Empty action={<Link to="/search" className="btn flex h-10 items-center px-4">{t('Search')}</Link>}>
            {t('No albums of {name} were found.', { name: page.title })}
          </Empty>
        )
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-4">
            {selecting && <p className="text-sm text-zinc-400">{t('Tick the albums you want, then Request selected at the bottom.')}</p>}
            <label className="flex min-h-[44px] items-center gap-2 text-sm sm:ml-auto">
              <input type="checkbox" role="switch" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
              {t('Only missing')}
            </label>
          </div>
          {groups.length === 0 ? (
            <Empty action={<button type="button" className="btn-quiet h-10" onClick={() => setOnlyMissing(false)}>{t('Show all')}</button>}>
              {t('Everything by {name} is on the server or requested.', { name: page.title })}
            </Empty>
          ) : groups.map((g) => (
            <section key={g.type} aria-label={GROUP_NAME[g.type]}>
              <h2 className="mb-3 text-lg font-medium">
                {GROUP_NAME[g.type]} <span className="text-sm font-normal text-zinc-500">({shown(g.albums).length})</span>
              </h2>
              <PosterGrid>
                {shown(g.albums).map((a) => (
                  <AlbumCard key={a.foreign_id} album={a} busy={busy} onRequest={requestOne} selecting={selecting}
                    checked={picked.has(a.foreign_id)} onToggle={toggle} />
                ))}
              </PosterGrid>
            </section>
          ))}
        </>
      )}
      {selecting && (
        <div className="sticky bottom-3 z-10 flex flex-wrap items-center gap-3 rounded-lg border border-zinc-700 bg-zinc-900/95 p-3 shadow-lg backdrop-blur">
          <span className="text-sm">{tp(chosen.length, '{n} album selected', '{n} albums selected')}</span>
          <label className="flex min-h-10 items-center gap-2 text-sm">
            <input type="checkbox" checked={newToo} disabled={busy} onChange={(e) => setNewToo(e.target.checked)} />
            {t('And new ones as they come out')}
          </label>
          <button type="button" className="btn h-10" disabled={busy || chosen.length === 0} onClick={requestChosen}>
            {t('Request selected ({n})', { n: chosen.length })}
          </button>
          <button type="button" className="btn-quiet h-10" onClick={stopSelecting}>{t('Cancel')}</button>
        </div>
      )}
      {page.source === 'musicbrainz' && page.album_count > 0 && <p className="text-xs text-zinc-500">{t('Albums come from MusicBrainz.')}</p>}
    </article>
  );
}

export default function ArtistPage({ canSetUp = false }) {
  const { id } = useParams();
  return <Details key={id} id={id} canSetUp={canSetUp} />;
}
