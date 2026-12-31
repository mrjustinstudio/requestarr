import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import EditRequest from '../components/EditRequest.jsx';
import { MatchBook } from '../components/MatchBook.jsx';
import { needsMatch } from '../unlisted.js';
import {
  Dot, ROW_BUTTONS, ROW_GRID, ROW_LINE, ROW_META, ROW_PICTURE, ROW_STATUS, ROW_WHO, RequestRow,
} from './Requests.jsx';
import { formatWords } from '../myRequests.js';
import { N, labels, t, tp } from '../i18n.js';
import When from '../components/When.jsx';
import { imageSrc } from '../pictures.js';

// ``onMatch`` opens the search for a book that isn't listed, which can't just
// be approved; declining one needs a reason. A request removed from Radarr
// or Sonarr is sent again or closed (declined, telling them why).
const YES = labels({ failed: N('Try again'), removed: N('Send again') });

function Actions({ r, onDone, onError, disabled, onMatch, onEdit }) {
  const no = r.status === 'removed' ? t('Close') : t('Decline');
  const why = r.status === 'removed'
    ? t('Why close {title}', { title: r.title })
    : t('Why decline {title}', { title: r.title });
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);

  const act = async (path, body) => {
    setBusy(true);
    try {
      await api(`/requests/${r.id}/${path}`, { method: 'POST', body });
      onDone();
    } catch (err) {
      onError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col items-end gap-2 @3xl:w-full">
      <div className="flex flex-wrap justify-end gap-2">
        {onMatch ? (
          <button className="btn h-10 w-36" disabled={busy || disabled} aria-label={t('Find {title}', { title: r.title })} onClick={onMatch}>{t('Find the book')}</button>
        ) : (
          <button className="btn h-10 w-36" disabled={busy || disabled} onClick={() => act('approve')}>
            {YES[r.status] || t('Approve')}
          </button>
        )}
        <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => setDeclining((v) => !v)}>{no}</button>
      </div>
      {onEdit && (
        <button className="btn-quiet h-10 w-36" disabled={busy || disabled} aria-label={t('Change {title}', { title: r.title })} onClick={onEdit}>
          {t('Change')}
        </button>
      )}
      {declining && (
        <div className="flex flex-wrap justify-end gap-2 @3xl:w-full @3xl:flex-nowrap">
          <input className="field w-56 min-w-0 @3xl:w-auto @3xl:flex-1" placeholder={t("Why (they'll see this)")} aria-label={why}
            value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className="btn-quiet h-10 w-36" disabled={busy || disabled || (onMatch && !reason.trim())} onClick={() => act('decline', { reason })}>{no}</button>
        </div>
      )}
    </div>
  );
}

// One request waiting for a yes or no, or for its book to be found.
function WaitingRow({ r, onDone, onError, disabled }) {
  const [matching, setMatching] = useState(false);
  const [editing, setEditing] = useState(false);
  const extra = (needsMatch(r) && matching && <MatchBook r={r} onDone={onDone} onCancel={() => setMatching(false)} />)
    || (editing && <EditRequest r={r} onCancel={() => setEditing(false)} onDone={() => { setEditing(false); onDone(); }} />);
  return (
    <RequestRow r={r} showUser extra={extra}>
      <Actions r={r} onDone={onDone} onError={onError} disabled={disabled}
        onMatch={needsMatch(r) ? () => setMatching((m) => !m) : undefined}
        onEdit={r.editable ? () => setEditing((v) => !v) : undefined} />
    </RequestRow>
  );
}

// An approved YouTube channel: an admin adds it in Pinchflat by hand, then
// marks it done, and whoever asked hears it's in.
// Declined instead when it can't be found.
function ChannelRow({ r, onDone, onError, disabled }) {
  const [busy, setBusy] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const act = async (path, body) => {
    setBusy(true);
    try {
      await api(`/requests/${r.id}/${path}`, { method: 'POST', body });
      onDone();
    } catch (err) {
      onError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <RequestRow r={r} showUser>
      <div className="flex flex-col items-end gap-2 @3xl:w-full">
        <div className="flex flex-wrap justify-end gap-2">
          <button className="btn h-10 w-36" disabled={busy || disabled} aria-label={t('Mark {title} done', { title: r.title })}
            onClick={() => act('done')}>
            {t('Mark done')}
          </button>
          <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => setDeclining((v) => !v)}>{t('Decline')}</button>
        </div>
        {r.pinchflat && (
          <a className="btn-quiet inline-flex h-10 w-36 items-center justify-center" href={r.pinchflat} target="_blank" rel="noopener noreferrer"
            aria-label={t('Open Pinchflat to add {title}', { title: r.title })}>
            {t('Open Pinchflat')}
          </a>
        )}
        {declining && (
          <div className="flex flex-wrap justify-end gap-2 @3xl:w-full @3xl:flex-nowrap">
            <input className="field w-56 min-w-0 @3xl:w-auto @3xl:flex-1" placeholder={t("Why (they'll see this)")}
              aria-label={t('Why decline {title}', { title: r.title })} value={reason} onChange={(e) => setReason(e.target.value)} />
            <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => act('decline', { reason })}>{t('Decline')}</button>
          </div>
        )}
      </div>
    </RequestRow>
  );
}

// Books asked for together (all of an author's, or a series), or an
// artist's albums: one row with "Approve these" and "Decline these", and
// the books or albums one by one when opened.
function BatchRow({ reqs, onDone, onError, disabled }) {
  const [open, setOpen] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const first = reqs[0];
  const music = first.kind === 'music';
  const count = music ? tp(reqs.length, '{n} album', '{n} albums') : tp(reqs.length, '{n} book', '{n} books');
  const label = first.batch_label || count;
  const formats = [...new Set(reqs.flatMap((r) => r.formats || []))];
  const shape = music ? 'aspect-square' : 'aspect-[2/3]';

  const act = async (path, body) => {
    setBusy(true);
    try {
      await api(`/requests/batch/${first.batch}/${path}`, { method: 'POST', body });
      onDone();
    } catch (err) {
      onError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={ROW_LINE}>
      <div className={ROW_GRID}>
        <div className={ROW_PICTURE}>
          {first.poster ? (
            <img src={imageSrc(first.poster)} alt="" loading="lazy" className={`${shape} w-10 shrink-0 rounded-sm object-cover`} />
          ) : (
            <div className={`${shape} w-10 shrink-0 rounded-sm bg-zinc-800`} aria-hidden="true" />
          )}
        </div>
        <div className="min-w-0">
          <div className="font-medium">{label}</div>
          <button type="button" className="inline-flex min-h-10 items-center text-sm text-amber-300 hover:underline" aria-expanded={open}
            onClick={() => setOpen((o) => !o)}>
            {music ? (open ? t('Hide the albums') : t('Show the albums')) : open ? t('Hide the books') : t('Show the books')}
          </button>
        </div>
        <div className={ROW_META}>
          <span className={ROW_WHO}>
            {first.user && <span className="@3xl:block">{first.user}</span>}
            {first.user && <Dot />}
            <When at={first.created_at} />
          </span>
          <Dot />
          <span className={ROW_STATUS}>{music ? count : `${count} · ${formatWords(formats)}`}</span>
        </div>
        <div className={ROW_BUTTONS}>
          <div className="flex flex-col items-end gap-2 @3xl:w-full">
          <div className="flex flex-wrap justify-end gap-2">
            <button className="btn h-10 w-36" disabled={busy || disabled} aria-label={t('Approve all {n}: {label}', { n: reqs.length, label })}
              onClick={() => act('approve')}>
              {t('Approve these')}
            </button>
            <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => setDeclining((v) => !v)}>{t('Decline these')}</button>
          </div>
          {declining && (
            <div className="flex flex-wrap justify-end gap-2 @3xl:w-full @3xl:flex-nowrap">
              <input className="field w-56 min-w-0 @3xl:w-auto @3xl:flex-1" placeholder={t("Why (they'll see this)")} aria-label={t('Why decline {title}', { title: label })}
                value={reason} onChange={(e) => setReason(e.target.value)} />
              <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => act('decline', { reason })}>{t('Decline')}</button>
            </div>
          )}
          </div>
        </div>
      </div>
      {open && (
        <ul className="@container mt-2 border-l border-zinc-800 pl-4">
          {reqs.map((r) => (
            <RequestRow key={r.id} r={r}>
              <Actions r={r} onDone={onDone} onError={onError} disabled={disabled} />
            </RequestRow>
          ))}
        </ul>
      )}
    </li>
  );
}

// Waiting requests with each batch of books (two or more) together, where
// the first of them was.
function grouped(waiting) {
  const count = {};
  for (const r of waiting) if (r.batch) count[r.batch] = (count[r.batch] || 0) + 1;
  const out = [];
  const seen = {};
  for (const r of waiting) {
    if (r.batch && count[r.batch] > 1) {
      if (!seen[r.batch]) {
        seen[r.batch] = { batch: r.batch, reqs: [] };
        out.push(seen[r.batch]);
      }
      seen[r.batch].reqs.push(r);
    } else {
      out.push({ req: r });
    }
  }
  return out;
}

// Approve every waiting request, and try the failed ones again, one at a time
// from here: each is one quick call, so a long list never runs into the
// reverse proxy's time limit, and you can watch it go. Ones that still can't
// be sent stay listed with the reason. The button is always at the top of
// the page, greyed out while nothing is waiting.
function ApproveAll({ waiting, running, setRunning, onDone }) {
  const [confirming, setConfirming] = useState(false);
  const [progress, setProgress] = useState(null);
  const [result, setResult] = useState(null);
  const count = waiting.length;
  const retries = waiting.filter((r) => r.status === 'failed').length;

  const run = async () => {
    setConfirming(false);
    setResult(null);
    setRunning(true);
    const failed = [];
    let sent = 0;
    for (const [i, r] of waiting.entries()) {
      setProgress({ at: i + 1, of: waiting.length });
      try {
        const out = await api(`/requests/${r.id}/approve`, { method: 'POST' });
        if (out.status === 'failed') failed.push({ id: r.id, title: r.title, why: out.error });
        else sent += 1;
      } catch (err) {
        failed.push({ id: r.id, title: r.title, why: err.message });
      }
    }
    setProgress(null);
    setRunning(false);
    setResult({ sent, failed });
    onDone();
  };

  return (
    <>
      {!running && !confirming && (
        <button
          className={count ? 'btn' : 'cursor-not-allowed rounded-md bg-zinc-800 px-4 py-2 font-medium text-zinc-500'}
          disabled={count === 0}
          onClick={() => setConfirming(true)}
        >
          {count ? t('Approve all ({n})', { n: count }) : t('Approve all')}
        </button>
      )}
      {confirming && count > 0 && (
        <div className="w-full rounded-lg border border-zinc-700 p-3 text-sm">
          <p className="mb-2">
            {tp(count, 'Approve and send the {n} waiting request?', 'Approve and send all {n}?')}
            {retries > 0 &&
              ` ${tp(count, "It couldn't be sent before, so it's tried again.", "Ones that couldn't be sent before are tried again.")}`}
          </p>
          <div className="flex flex-wrap gap-2">
            <button className="btn" onClick={run}>{t('Yes, approve {n}', { n: count })}</button>
            <button className="btn-quiet" onClick={() => setConfirming(false)}>{t('Cancel')}</button>
          </div>
        </div>
      )}
      {progress && (
        <p role="status" className="w-full text-sm text-zinc-300">
          {t('Approving {at} of {of}…', { at: progress.at, of: progress.of })}
        </p>
      )}
      {result && (
        <div role="status" className="w-full text-sm">
          {result.failed.length === 0 ? (
            <p className="text-emerald-400">{t('Approved and sent all {n}.', { n: result.sent })}</p>
          ) : (
            <>
              <p>
                {result.sent > 0 && `${t('Approved and sent {n}.', { n: result.sent })} `}
                {tp(result.failed.length, "{n} couldn't be sent and is still listed below:", "{n} couldn't be sent and are still listed below:")}
              </p>
              <ul className="mt-1 list-disc pl-5 text-red-400">
                {result.failed.map((f) => (
                  <li key={f.id}>
                    {f.title}: {f.why}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </>
  );
}

export default function Approvals() {
  const [waiting, setWaiting] = useState(null);
  const [removed, setRemoved] = useState(null);
  const [channels, setChannels] = useState(null);
  const [recent, setRecent] = useState(null);
  const [error, setError] = useState(null);
  const [running, setRunning] = useState(false);

  const load = useCallback(async () => {
    try {
      const [pending, failed, gone, toAdd, all] = await Promise.all([
        api('/requests?status=pending'),
        api('/requests?status=failed'),
        api('/requests?status=removed'),
        // Channels to add never stop the rest of the page.
        api('/requests?status=approved&kind=youtube').catch(() => []),
        api('/requests?limit=50'),
      ]);
      setWaiting([...failed, ...pending]);
      setRemoved(gone);
      setChannels(toAdd);
      // Channels to add are listed once, in their own card.
      setRecent(all.filter((r) => !['pending', 'failed', 'removed'].includes(r.status) && !(r.kind === 'youtube' && r.status === 'approved')));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold leading-tight">{t('Approvals')}</h1>
      <div className="card">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-medium">{t('Waiting for you')}</h2>
          <ApproveAll waiting={(waiting || []).filter((r) => !needsMatch(r))} running={running} setRunning={setRunning} onDone={load} />
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {waiting && waiting.length === 0 && <p className="text-sm text-zinc-400">{t('Nothing waiting.')}</p>}
        <ul className="@container">
          {waiting && grouped(waiting).map((g) =>
            g.batch ? (
              <BatchRow key={g.batch} reqs={g.reqs} onDone={load} onError={setError} disabled={running} />
            ) : (
              <WaitingRow key={g.req.id} r={g.req} onDone={load} onError={setError} disabled={running} />
            ),
          )}
        </ul>
      </div>
      {/* Never part of Approve all: someone deleted these on purpose, maybe. */}
      {removed && removed.length > 0 && (
        <div className="card">
          <h2 className="text-lg font-medium">{t('Removed from Radarr or Sonarr')}</h2>
          <p className="mb-2 text-sm text-zinc-400">
            {t("Someone deleted these there, so they aren't followed any more, and nothing adds them back by itself. Send one again, or close it.")}
          </p>
          <ul className="@container">
            {removed.map((r) => <WaitingRow key={r.id} r={r} onDone={load} onError={setError} disabled={running} />)}
          </ul>
        </div>
      )}
      {channels && channels.length > 0 && (
        <div className="card">
          <h2 className="text-lg font-medium">{t('YouTube channels to add')}</h2>
          <p className="mb-2 text-sm text-zinc-400">
            {t("Requestarr never adds these itself. Add each channel by hand, in Pinchflat or another tool, then press Mark done, and whoever asked hears it's in.")}
          </p>
          <ul className="@container">
            {channels.map((r) => <ChannelRow key={r.id} r={r} onDone={load} onError={setError} disabled={running} />)}
          </ul>
        </div>
      )}
      {recent && recent.length > 0 && (
        <div className="card">
          <h2 className="mb-2 text-lg font-medium">{t('Recent requests')}</h2>
          <ul className="@container">
            {recent.map((r) => <RequestRow key={r.id} r={r} showUser />)}
          </ul>
        </div>
      )}
    </div>
  );
}
