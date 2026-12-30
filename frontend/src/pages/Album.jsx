import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import Check from 'lucide-react/icons/check';
import ExternalLink from 'lucide-react/icons/external-link';
import { api } from '../api.js';
import { requestedNotice } from '../kinds.js';
import { albumState, artistPath, askable, secondaryWord, trackLength, typeWord } from '../music.js';
import MoreMenu from '../components/MoreMenu.jsx';
import MusicAction from '../components/MusicAction.jsx';
import PlayLink from '../components/PlayLink.jsx';
import { ReportProblem } from '../components/ReportProblem.jsx';
import { onServer } from '../problems.js';
import { MusicNotSetUp, MusicTrouble } from '../components/MusicStates.jsx';
import { GreyLines, TitleLoading } from '../components/PageStates.jsx';
import RequestOptions from '../components/RequestOptions.jsx';
import { NO_OPTIONS, optionsBody, optionsNotice, optionsOffered } from '../requestOptions.js';
import { useReadyKinds, useRights } from '../setUp.js';
import { useToast } from '../toasts.js';
import { useFocusLater } from '../focusLater.js';
import { BackButton, BigPicture } from './Title.jsx';
import { Bio } from './Person.jsx';
import { t, tp } from '../i18n.js';

// A quiet button in the row of actions.
const QUIET = 'btn-quiet flex h-10 items-center gap-2 px-3';
// The Request options box and the report form, for moving focus into them.
const OPTIONS_BOX = 'music-request-options';
const REPORT_BOX = 'music-report';

// The tracks, by disc when there's more than one. Tracks on the server get a tick.
function Tracks({ tracks }) {
  const discs = [...new Set(tracks.map((x) => x.disc || 1))];
  return (
    <div className="max-w-2xl space-y-4">
      {discs.map((disc) => (
        <section key={disc} aria-label={discs.length > 1 ? t('Disc {n}', { n: disc }) : t('Tracks')}>
          <h2 className="mb-2 text-lg font-medium">{discs.length > 1 ? t('Disc {n}', { n: disc }) : t('Tracks')}</h2>
          <ol className="divide-y divide-zinc-800 rounded-md border border-zinc-800">
            {tracks.filter((x) => (x.disc || 1) === disc).map((x, i) => (
              <li key={`${disc}-${x.number ?? i}-${x.title}`} className="grid grid-cols-[2rem_minmax(0,1fr)_auto_1.5rem] items-center gap-2 px-3 py-2 text-sm">
                <span className="text-right text-zinc-500">{x.number ?? ''}</span>
                <span className="truncate" title={x.title}>{x.title}</span>
                <span className="text-zinc-500">{trackLength(x.length)}</span>
                <span className="flex justify-center text-emerald-400">
                  {x.here && <span role="img" aria-label={t('On the server')} title={t('On the server')}><Check size={20} aria-hidden="true" /></span>}
                </span>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}

function Details({ id, canSetUp }) {
  const ready = useReadyKinds().includes('music');
  const rights = useRights();
  const toast = useToast();
  const [album, setAlbum] = useState(null);
  const [failed, setFailed] = useState(null);
  const [tries, setTries] = useState(0);
  const [busy, setBusy] = useState(false);
  // Request options: admins and request managers can ask for someone else.
  // They open from the "…" menu.
  const [showOptions, setShowOptions] = useState(false);
  const [reporting, setReporting] = useState(false);
  const [options, setOptions] = useState(NO_OPTIONS);
  const [people, setPeople] = useState(null);
  // Where focus goes when what had it goes away.
  const focusLater = useFocusLater();
  const heading = useRef(null);
  const moreButton = useRef(null);
  const brainz = useRef(null);

  const path = `/music/album/${encodeURIComponent(id)}`;
  useEffect(() => {
    if (!ready) return undefined;
    let live = true;
    api(path).then((a) => live && setAlbum(a), (err) => live && setFailed(err));
    return () => {
      live = false;
    };
  }, [path, ready, tries]);

  const request = async (a) => {
    setBusy(true);
    try {
      const req = await api('/requests', { method: 'POST', body: { kind: 'music', foreign_id: a.foreign_id, ...optionsBody(options) } });
      // Saved, but Lidarr didn't take it: that's an error, kept until closed.
      if (req.status === 'failed') toast.failed(requestedNotice(req));
      else toast.done(optionsNotice(req, people || [], options) || requestedNotice(req));
      setShowOptions(false);
      setOptions(NO_OPTIONS);
      // The button turns into where it stands: focus goes on along the row.
      focusLater(brainz);
      // Where it stands now. If that fails, the page keeps what it showed.
      setAlbum(await api(path).catch(() => a));
    } catch (err) {
      toast.failed(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!album) {
    const retry = () => {
      setFailed(null);
      setTries((n) => n + 1);
      focusLater(heading);
    };
    return (
      <div className="space-y-4">
        <BackButton />
        {!ready ? <MusicNotSetUp canSetUp={canSetUp} />
          : failed ? <MusicTrouble what="album" failed={failed} path={path} onRetry={retry} />
            : <TitleLoading label={t('Loading the album')}><GreyLines /></TitleLoading>}
      </div>
    );
  }
  const seconds = album.tracks.reduce((sum, x) => sum + (x.length || 0), 0);
  const facts = [
    album.year,
    typeWord(album.type),
    ...(album.secondary || []).map(secondaryWord),
    album.tracks_total ? tp(album.tracks_total, '{n} track', '{n} tracks') : null,
    seconds ? trackLength(seconds) : null,
  ].filter(Boolean);
  const canAsk = askable(album);
  const target = rights.report ? onServer(album) : null;
  // The "…" menu: what's used less often.
  const offered = canAsk && optionsOffered(rights, 'music');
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
    target && !reporting && {
      label: t('Report a problem'),
      onSelect: () => {
        setReporting(true);
        focusLater(REPORT_BOX);
      },
    },
  ].filter(Boolean);
  const reported = (sent) => {
    setReporting(false);
    if (sent) toast.done(t('Thanks. An admin will look at it.'));
    focusLater(moreButton, heading);
  };
  return (
    <article className="space-y-6">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={album.poster} alt={t('Cover of {title}', { title: album.title })} kind="music" badge={album.badge} square />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 ref={heading} tabIndex={-1} className="text-2xl font-semibold leading-tight">{album.title}</h1>
          {album.artist && (
            <p className="text-zinc-300">
              {t('by {author}', {
                author: album.artist_id
                  ? <Link to={artistPath(album.artist_id)} className="text-amber-300 underline">{album.artist}</Link>
                  : album.artist,
              })}
            </p>
          )}
          {facts.length > 0 && <p className="text-sm text-zinc-500">{facts.join(' · ')}</p>}
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          <p className="text-sm text-zinc-400">{albumState(album)}</p>
          {/* One row: the main action, quiet ones, then the "…" menu. */}
          <div className="flex flex-wrap items-center gap-2">
            <MusicAction item={album} busy={busy} onRequest={request} className="h-10 w-36" card={false} />
            <PlayLink play={album.play} title={album.title} className="h-10 px-3" />
            <a ref={brainz} className={QUIET} href={`https://musicbrainz.org/release-group/${encodeURIComponent(album.foreign_id)}`} target="_blank" rel="noreferrer"
              aria-label={t('{title} on MusicBrainz', { title: album.title })}>
              MusicBrainz
              <ExternalLink size={20} aria-hidden="true" className="text-zinc-400" />
            </a>
            <MoreMenu ref={moreButton} label={t('More for {title}', { title: album.title })} items={more} />
          </div>
          {reporting && target && (
            <div id={REPORT_BOX} tabIndex={-1} aria-label={t('Report a problem with {title}', { title: album.title })}
              className="max-w-2xl outline-none">
              <ReportProblem kind="music" title={album.title} target={target}
                onCancel={() => reported(false)} onDone={() => reported(true)} />
            </div>
          )}
          {canAsk && (
            <RequestOptions boxId={OPTIONS_BOX} item={{ ...album, kind: 'music' }} value={options} onChange={setOptions} people={people} onPeople={setPeople}
              open={showOptions} onClose={() => {
                setShowOptions(false);
                focusLater(moreButton);
              }} />
          )}
          <Bio text={album.overview} />
        </div>
      </div>
      {album.note && <p className="text-sm text-amber-300">{album.note}</p>}
      {album.tracks.length > 0 && <Tracks tracks={album.tracks} />}
      {album.source === 'musicbrainz' && album.tracks.length > 0 && (
        <p className="text-xs text-zinc-500">{t('Tracks come from MusicBrainz.')}</p>
      )}
    </article>
  );
}

export default function AlbumPage({ canSetUp = false }) {
  const { id } = useParams();
  return <Details key={id} id={id} canSetUp={canSetUp} />;
}
