import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { MatchBook } from '../components/MatchBook.jsx';
import { needsMatch } from '../unlisted.js';
import {
  Dot, ROW_BUTTONS, ROW_GRID, ROW_LINE, ROW_META, ROW_PICTURE, ROW_STATUS, ROW_WHO, RequestRow,
} from './Requests.jsx';

// ``onMatch`` opens the search for a book that isn't listed, which can't just
// be approved; declining one needs a reason. A request removed from Radarr
// or Sonarr is sent again or closed (declined, telling them why).
const YES = { failed: 'Try again', removed: 'Send again' };

function Actions({ r, onDone, onError, disabled, onMatch }) {
  const no = r.status === 'removed' ? 'Close' : 'Decline';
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
      <div className="flex gap-2">
        {onMatch ? (
          <button className="btn h-10 w-36" disabled={busy || disabled} aria-label={`Find ${r.title}`} onClick={onMatch}>Find the book</button>
        ) : (
          <button className="btn h-10 w-36" disabled={busy || disabled} onClick={() => act('approve')}>
            {YES[r.status] || 'Approve'}
          </button>
        )}
        <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => setDeclining((v) => !v)}>{no}</button>
      </div>
      {declining && (
        <div className="flex gap-2 @3xl:w-full">
          <input className="field w-56 min-w-0 @3xl:w-auto @3xl:flex-1" placeholder="Why (they'll see this)" aria-label={`Why ${no.toLowerCase()} ${r.title}`}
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
  return (
    <RequestRow r={r} showUser
      extra={needsMatch(r) && matching && <MatchBook r={r} onDone={onDone} onCancel={() => setMatching(false)} />}>
      <Actions r={r} onDone={onDone} onError={onError} disabled={disabled} onMatch={needsMatch(r) ? () => setMatching((m) => !m) : undefined} />
    </RequestRow>
  );
}

// Books asked for together (all of an author's, or a series): one row with
// "Approve these" and "Decline these", and the books one by one when opened.
function BatchRow({ reqs, onDone, onError, disabled }) {
  const [open, setOpen] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const first = reqs[0];
  const label = first.batch_label || `${reqs.length} books`;
  const formats = [...new Set(reqs.flatMap((r) => r.formats || []))];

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
            <img src={first.poster} alt="" loading="lazy" className="aspect-[2/3] w-10 shrink-0 rounded-sm object-cover" />
          ) : (
            <div className="aspect-[2/3] w-10 shrink-0 rounded-sm bg-zinc-800" aria-hidden="true" />
          )}
        </div>
        <div className="min-w-0">
          <div className="font-medium">{label}</div>
          <button type="button" className="inline-flex min-h-10 items-center text-sm text-amber-300 hover:underline" aria-expanded={open}
            onClick={() => setOpen((o) => !o)}>
            {open ? 'Hide the books' : 'Show the books'}
          </button>
        </div>
        <div className={ROW_META}>
          <span className={ROW_WHO}>
            {first.user && <span className="@3xl:block">{first.user}</span>}
            {first.user && <Dot />}
            {new Date(first.created_at).toLocaleDateString()}
          </span>
          <Dot />
          <span className={ROW_STATUS}>{reqs.length} books · {formats.join(' and ')}</span>
        </div>
        <div className={ROW_BUTTONS}>
          <div className="flex flex-col items-end gap-2 @3xl:w-full">
          <div className="flex gap-2">
            <button className="btn h-10 w-36" disabled={busy || disabled} aria-label={`Approve all ${reqs.length}: ${label}`}
              onClick={() => act('approve')}>
              Approve these
            </button>
            <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => setDeclining((v) => !v)}>Decline these</button>
          </div>
          {declining && (
            <div className="flex gap-2 @3xl:w-full">
              <input className="field w-56 min-w-0 @3xl:w-auto @3xl:flex-1" placeholder="Why (they'll see this)" aria-label={`Why decline ${label}`}
                value={reason} onChange={(e) => setReason(e.target.value)} />
              <button className="btn-quiet h-10 w-36" disabled={busy || disabled} onClick={() => act('decline', { reason })}>Decline</button>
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
          {count ? `Approve all (${count})` : 'Approve all'}
        </button>
      )}
      {confirming && count > 0 && (
        <div className="w-full rounded-lg border border-zinc-700 p-3 text-sm">
          <p className="mb-2">
            {count === 1 ? 'Approve and send the 1 waiting request?' : `Approve and send all ${count}?`}
            {retries > 0 &&
              (count === 1
                ? " It couldn't be sent before, so it's tried again."
                : " Ones that couldn't be sent before are tried again.")}
          </p>
          <div className="flex flex-wrap gap-2">
            <button className="btn" onClick={run}>Yes, approve {count}</button>
            <button className="btn-quiet" onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </div>
      )}
      {progress && (
        <p role="status" className="w-full text-sm text-zinc-300">
          Approving {progress.at} of {progress.of}…
        </p>
      )}
      {result && (
        <div role="status" className="w-full text-sm">
          {result.failed.length === 0 ? (
            <p className="text-emerald-400">Approved and sent all {result.sent}.</p>
          ) : (
            <>
              <p>
                {result.sent > 0 && `Approved and sent ${result.sent}. `}
                {result.failed.length === 1
                  ? "1 couldn't be sent and is still listed below:"
                  : `${result.failed.length} couldn't be sent and are still listed below:`}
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
  const [recent, setRecent] = useState(null);
  const [error, setError] = useState(null);
  const [running, setRunning] = useState(false);

  const load = useCallback(async () => {
    try {
      const [pending, failed, gone, all] = await Promise.all([
        api('/requests?status=pending'),
        api('/requests?status=failed'),
        api('/requests?status=removed'),
        api('/requests?limit=50'),
      ]);
      setWaiting([...failed, ...pending]);
      setRemoved(gone);
      setRecent(all.filter((r) => !['pending', 'failed', 'removed'].includes(r.status)));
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
      <div className="card">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-medium">Waiting for you</h2>
          <ApproveAll waiting={(waiting || []).filter((r) => !needsMatch(r))} running={running} setRunning={setRunning} onDone={load} />
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {waiting && waiting.length === 0 && <p className="text-sm text-zinc-400">Nothing waiting.</p>}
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
          <h2 className="text-lg font-medium">Removed from Radarr or Sonarr</h2>
          <p className="mb-2 text-sm text-zinc-400">
            Someone deleted these there, so they aren't followed any more, and nothing adds them back by itself.
            Send one again, or close it.
          </p>
          <ul className="@container">
            {removed.map((r) => <WaitingRow key={r.id} r={r} onDone={load} onError={setError} disabled={running} />)}
          </ul>
        </div>
      )}
      {recent && recent.length > 0 && (
        <div className="card">
          <h2 className="mb-2 text-lg font-medium">Recent requests</h2>
          <ul className="@container">
            {recent.map((r) => <RequestRow key={r.id} r={r} showUser />)}
          </ul>
        </div>
      )}
    </div>
  );
}
