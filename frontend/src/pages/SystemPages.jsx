import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import ClipboardCopy from 'lucide-react/icons/clipboard-copy';
import { api } from '../api.js';
import { withBase } from '../base.js';
import ReleaseNotes from '../components/ReleaseNotes.jsx';
import { GUIDE, SOURCE, WEBSITE, fixFor } from '../system.js';
import { useToast } from '../toasts.js';
import { N, labels, t, tp } from '../i18n.js';
import { dateText, dateTimeText, whenTime } from '../dates.js';
import { useConfirm } from '../confirm.js';
import { LoadingLines } from '../components/PageStates.jsx';

// System > Status, Tasks, Backup and Updates (admins). Logs is its own file.

function size(bytes) {
  if (bytes == null) return '—';
  if (bytes < 1024) return t('{bytes} bytes', { bytes });
  const units = ['KB', 'MB', 'GB', 'TB'];
  let n = bytes / 1024;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  return `${n < 10 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

function when(iso) {
  if (!iso) return '—';
  return dateTimeText(iso);
}

const KIND = labels({
  manual: N('Made by hand'),
  daily: N('Daily'),
  'before-restore': N('Before a restore'),
  'before-upgrade': N('Before an upgrade'),
  uploaded: N('Uploaded'),
});

// --- Backups ---------------------------------------------------------------------

export function BackupsSection() {
  const ask = useConfirm();
  const [data, setData] = useState(null);
  const [choice, setChoice] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // What's about to be restored: a backup from the list, or a picked file.
  const [pending, setPending] = useState(null);
  const fileInput = useRef(null);
  const confirmBox = useRef(null);

  const load = useCallback(async () => {
    try {
      const d = await api('/settings/backups');
      setData(d);
      setChoice((c) => c || { daily: d.settings.daily, keep: String(d.settings.keep) });
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    let live = true;
    api('/settings/backups')
      .then((d) => {
        if (!live) return;
        setData(d);
        setChoice({ daily: d.settings.daily, keep: String(d.settings.keep) });
      })
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    if (pending) confirmBox.current?.focus();
  }, [pending]);

  const run = async (work, done) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const out = await work();
      if (done) setNotice(done(out));
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const backUp = () => run(() => api('/settings/backups', { method: 'POST' }), (b) => t('Backed up ({size}).', { size: size(b.size) }));

  const saveChoice = () => {
    const keep = Number(choice.keep);
    run(
      () => api('/settings/backups/settings', { method: 'PUT', body: { daily: choice.daily, keep } }),
      () => t('Saved.'),
    );
  };

  const remove = async (b) => {
    const sure = await ask({
      title: t('Delete the backup from {when}?', { when: when(b.made_at) }),
      body: t("This can't be undone."),
      confirm: t('Delete backup'),
    });
    if (!sure) return;
    run(() => api(`/settings/backups/${encodeURIComponent(b.name)}`, { method: 'DELETE' }), () => t('Deleted.'));
  };

  const restore = () => {
    const what = pending;
    setPending(null);
    run(
      () =>
        what.file
          ? api('/settings/backups/upload', { method: 'POST', file: what.file })
          : api(`/settings/backups/${encodeURIComponent(what.backup.name)}/restore`, {
              method: 'POST',
              body: { confirm: true },
            }),
      // reload: the notice gets a Reload button.
      (out) => ({
        reload: true,
        text: t('Restored the backup from {when}. A backup of how things were just before is in the list, if you need to undo it. Reload the page to see everything as it is now.', {
          when: when(out.restored.made_at),
        }),
      }),
    );
  };

  const pickFile = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) setPending({ file });
  };

  const keepOk = /^\d+$/.test(choice?.keep || '') && Number(choice.keep) >= 1 && Number(choice.keep) <= 60;

  return (
    <div className="max-w-4xl space-y-6">
      <section className="card space-y-3" aria-labelledby="backups-title">
        <div>
          <h2 id="backups-title" className="text-lg font-medium">{t('Backups')}</h2>
          <p className="mt-1 text-sm text-zinc-400">
            {t("A backup holds Requestarr's database (users, requests, problem reports, alerts and every setting) and profile photos. Never your media.")}
          </p>
        </div>
        <p className="rounded-md border border-amber-700 bg-amber-950/40 px-3 py-2 text-sm">
          {t('Backups contain your keys (Radarr, Sonarr, TMDB, email) and password hashes. Keep them private.')}
        </p>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn" disabled={busy} onClick={backUp}>{t('Back up now')}</button>
          <button type="button" className="btn-quiet" disabled={busy} onClick={() => fileInput.current?.click()}>
            {t('Restore from a file…')}
          </button>
          <input ref={fileInput} type="file" accept=".zip,application/zip" className="hidden"
            aria-label={t('Backup file to restore')} onChange={pickFile} />
        </div>
        {pending && (
          <div ref={confirmBox} tabIndex={-1} role="alertdialog" aria-labelledby="restore-title"
            className="space-y-2 rounded-md border border-red-400 p-3 text-sm outline-none">
            <p id="restore-title" className="font-medium">
              {pending.file
                ? t('Restore from {name}?', { name: pending.file.name })
                : t('Restore the backup from {when}?', { when: when(pending.backup.made_at) })}
            </p>
            <p className="text-zinc-400">
              {t('Everything in Requestarr goes back to how it was then. Requestarr backs up how things are now first, so you can undo it. People may have to sign in again.')}
            </p>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn" onClick={restore}>{t('Yes, restore')}</button>
              <button type="button" className="btn-quiet" onClick={() => setPending(null)}>{t('Cancel')}</button>
            </div>
          </div>
        )}
        {notice && (
          <div role="status" className="text-sm text-emerald-400">
            {notice.text ?? notice}{' '}
            {notice.reload && (
              <button type="button" className="btn-quiet ml-1" onClick={() => window.location.reload()}>{t('Reload')}</button>
            )}
          </div>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {data && data.backups.length === 0 && <p className="text-sm text-zinc-400">{t('No backups yet.')}</p>}
        {data && data.backups.length > 0 && (
          <ul aria-label={t('Backups')} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
            {data.backups.map((b) => (
              <li key={b.name} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2">
                <div className="mr-auto min-w-0">
                  <p>{when(b.made_at)}</p>
                  <p className="text-xs text-zinc-400">
                    <span>{b.broken ? t('Damaged') : KIND[b.kind] || b.kind}</span> · <span>{size(b.size)}</span>
                    {b.version && <> · <span>Requestarr {b.version}</span></>}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1">
                  <a className="btn-quiet" href={withBase(`/api/settings/backups/${encodeURIComponent(b.name)}`)}
                    download={b.name} aria-label={t('Download the backup from {when}', { when: when(b.made_at) })}>{t('Download')}</a>
                  {!b.broken && (
                    <button type="button" className="btn-quiet" disabled={busy}
                      onClick={() => setPending({ backup: b })}
                      aria-label={t('Restore the backup from {when}', { when: when(b.made_at) })}>{t('Restore')}</button>
                  )}
                  <button type="button" className="btn-quiet" disabled={busy} onClick={() => remove(b)}
                    aria-label={t('Delete the backup from {when}', { when: when(b.made_at) })}>{t('Delete')}</button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {choice && (
        <form className="card space-y-3" aria-labelledby="daily-title"
          onSubmit={(e) => { e.preventDefault(); if (keepOk) saveChoice(); }}>
          <h2 id="daily-title" className="text-lg font-medium">{t('Daily backup')}</h2>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={choice.daily}
              onChange={(e) => setChoice({ ...choice, daily: e.target.checked })} />
            {t('Back up by itself once a day')}
          </label>
          <label className="block text-sm">
            <span className="text-zinc-400">{t('Daily backups to keep')}</span>
            <input className="field mt-1 w-24" inputMode="numeric" value={choice.keep}
              aria-invalid={!keepOk} onChange={(e) => setChoice({ ...choice, keep: e.target.value.trim() })} />
          </label>
          <p className="text-xs text-zinc-500">
            {t('Older daily backups are deleted as new ones are made (1 to 60). Ones made by hand, before a restore or uploaded stay until you delete them.')}
          </p>
          <button className="btn" disabled={busy || !keepOk}>{t('Save')}</button>
        </form>
      )}
    </div>
  );
}

// --- Status ----------------------------------------------------------------------

function every(seconds) {
  if (!seconds) return t('Off');
  if (seconds % 86400 === 0) return seconds === 86400 ? t('Every day') : tp(seconds / 86400, 'Every {n} day', 'Every {n} days');
  if (seconds % 3600 === 0) return seconds === 3600 ? t('Every hour') : tp(seconds / 3600, 'Every {n} hour', 'Every {n} hours');
  if (seconds % 60 === 0) return seconds === 60 ? t('Every minute') : tp(seconds / 60, 'Every {n} minute', 'Every {n} minutes');
  return tp(seconds, 'Every {n} second', 'Every {n} seconds');
}

function day(iso) {
  if (!iso) return '';
  return dateText(iso);
}

// "Requestarr 1.0.0 is out. What's new", or how the last look went. On
// System > Updates itself it leaves out the link to that page.
export function UpdateLine({ update, here = false }) {
  if (!update) return null;
  if (!update.on) return <span>{t('Looking for new versions is off.')}</span>;
  if (update.newer && update.latest) {
    return (
      <span>
        {t('Requestarr {version} is out.', { version: update.latest.version })}{' '}
        {!here && <Link to="/system/updates" className="text-amber-300 underline">{t("What's new")}</Link>}
      </span>
    );
  }
  if (!update.checked_at) return <span>{t('Not checked for new versions yet.')}</span>;
  return <span>{t('Up to date (checked {when}).', { when: when(update.checked_at) })}</span>;
}

// System > Status, Tasks and Updates load the same way: now, then every
// 30 seconds while open, and again after an action.
function usePolled(path) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(async () => {
    try {
      setData(await api(path));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [path]);
  useEffect(() => {
    let live = true;
    const tick = () =>
      api(path)
        .then((d) => live && (setData(d), setError(null)))
        .catch((err) => live && setError(err.message));
    tick();
    const timer = setInterval(tick, 30000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [path]);
  return { data, error, load };
}

function Waiting({ error }) {
  if (error) return <p role="alert" className="text-sm text-red-400">{error}</p>;
  return <LoadingLines count={4} />;
}

// --- System > Status -----------------------------------------------------------

function Check({ check }) {
  const fix = fixFor(check);
  return (
    <li className="flex flex-wrap items-start gap-x-4 gap-y-2 py-2">
      <span aria-hidden="true" className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${check.ok ? 'bg-emerald-400' : 'bg-red-400'}`} />
      <div className="mr-auto min-w-0">
        <p className="font-medium">
          {check.name}
          <span className="sr-only">: {check.ok ? t('fine') : t('needs a look')}</span>
        </p>
        <p className="text-zinc-400">{check.detail}</p>
        {check.since && <p className="text-xs text-zinc-500">{t('Since {time}', { time: whenTime(check.since) })}</p>}
      </div>
      {fix?.to && (
        <Link to={fix.to} className="btn-quiet whitespace-nowrap" aria-label={t('How to fix: {name}', { name: check.name })}>
          {t('How to fix')}
        </Link>
      )}
      {fix?.href && (
        <a href={fix.href} target="_blank" rel="noreferrer" className="btn-quiet whitespace-nowrap"
          aria-label={t('How to fix: {name}', { name: check.name })}>{t('How to fix')}</a>
      )}
    </li>
  );
}

export function StatusPage() {
  const { data: info, error } = usePolled('/system/info');
  if (!info) return <div className="max-w-4xl"><Waiting error={error} /></div>;
  const problems = info.checks.filter((c) => !c.ok).length;
  const about = info.about;
  return (
    <div className="max-w-4xl space-y-6">
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <section className="card space-y-3" aria-labelledby="health-title">
        <h2 id="health-title" className="text-lg font-medium">{t('Health')}</h2>
        <p className={`text-sm ${problems ? 'text-red-300' : 'text-zinc-400'}`}>
          {problems
            ? tp(problems, '{n} thing needs a look.', '{n} things need a look.')
            : t('Everything looks right.')}
        </p>
        <ul aria-label={t('Health')} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
          {info.checks.map((c) => <Check key={c.key} check={c} />)}
        </ul>
      </section>
      <section className="card space-y-3" aria-labelledby="about-title">
        <h2 id="about-title" className="text-lg font-medium">{t('About')}</h2>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-zinc-400">{t('Version')}</dt>
          <dd>{info.version}</dd>
          <dt className="text-zinc-400">{t('New version')}</dt>
          <dd><UpdateLine update={info.update} /></dd>
          <dt className="text-zinc-400">{t('Database')}</dt>
          <dd>
            {size(info.database_bytes)}{' '}
            <span className="text-zinc-500">{t('(database schema {version})', { version: info.schema_version })}</span>
          </dd>
          <dt className="text-zinc-400">{t('Free space')}</dt>
          <dd>{size(info.free_bytes)}</dd>
          <dt className="text-zinc-400">{t('Last backup')}</dt>
          <dd>
            {info.last_backup ? when(info.last_backup.made_at) : t('None yet')}{' '}
            <Link to="/system/backup" className="text-amber-300 underline">{t('Backup')}</Link>
          </dd>
          <dt className="text-zinc-400">{t('Started')}</dt>
          <dd>{when(about.started_at)}</dd>
          <dt className="text-zinc-400">{t('Runs on')}</dt>
          <dd>{about.runtime}{about.in_docker ? ` · ${t('in Docker')}` : ''}</dd>
          <dt className="text-zinc-400">{t('Data folder')}</dt>
          <dd className="break-all font-mono text-xs leading-5">{about.data_dir}</dd>
          {about.url_base && (
            <>
              <dt className="text-zinc-400">{t('URL base')}</dt>
              <dd className="font-mono text-xs leading-5">{about.url_base}</dd>
            </>
          )}
        </dl>
      </section>
      <section className="card space-y-2" aria-labelledby="more-title">
        <h2 id="more-title" className="text-lg font-medium">{t('More info')}</h2>
        <ul className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
          <li><a href={GUIDE} target="_blank" rel="noreferrer" className="text-amber-300 underline">{t('Guides')}</a></li>
          <li><a href={WEBSITE} target="_blank" rel="noreferrer" className="text-amber-300 underline">{t('Website')}</a></li>
          <li><a href={SOURCE} target="_blank" rel="noreferrer" className="text-amber-300 underline">{t('Source code')}</a></li>
          <li><a href={`${SOURCE}/issues`} target="_blank" rel="noreferrer" className="text-amber-300 underline">{t('Report a bug')}</a></li>
        </ul>
        <Diagnostics />
      </section>
    </div>
  );
}

// "Copy diagnostics" (STUDIO-GAPS.md, gap 7): a report to paste into a bug
// report, without names, addresses, keys or file paths. Where the browser
// can't copy (an http:// address), it shows the report to copy by hand.
function Diagnostics() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState(null);
  const box = useRef(null);
  // The report to copy by hand: put the keyboard (and a screen reader) on it.
  useEffect(() => {
    if (shown) box.current?.focus();
  }, [shown]);
  const copy = async () => {
    setBusy(true);
    try {
      const { text } = await api('/system/diagnostics');
      try {
        await navigator.clipboard.writeText(text);
        setShown(null);
        toast.done(t('Diagnostics copied. Paste them into your bug report.'));
      } catch {
        setShown(text);
      }
    } catch (err) {
      toast.failed(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-2 border-t border-zinc-800 pt-3">
      <p className="text-sm text-zinc-400">
        {t('For a bug report: how this server is doing, without names, addresses, keys or file paths.')}
      </p>
      <button type="button" className="btn-quiet inline-flex items-center gap-2" onClick={copy} disabled={busy}>
        <ClipboardCopy size={18} aria-hidden="true" />
        {t('Copy diagnostics')}
      </button>
      {shown && (
        <label className="block space-y-1 text-sm">
          <span className="text-zinc-400">{t("This browser can't copy here. Select it all and copy it:")}</span>
          <textarea ref={box} readOnly className="field h-48 w-full font-mono text-xs" value={shown} onFocus={(e) => e.target.select()} />
        </label>
      )}
    </div>
  );
}

// --- System > Tasks ------------------------------------------------------------

function LastRun({ job, update }) {
  if (job.running) return <span className="text-amber-300">{t('Running now')}</span>;
  // The version check never fails as a task: it keeps the last answer, so
  // say here when GitHub couldn't be reached.
  if (job.key === 'update' && update?.on && update.problem && update.tried_at) {
    const why = update.problem === 'ValueError' ? t("GitHub's answer couldn't be read.") : t("GitHub couldn't be reached.");
    return (
      <>
        {when(update.tried_at)}{' '}
        <span className="text-red-400">{t('failed: {error}', { error: why })}</span>
      </>
    );
  }
  if (!job.last_start) return <span>{t('Not run yet')}</span>;
  return (
    <>
      {when(job.last_end || job.last_start)}{' '}
      {job.last_ok
        ? <span className="text-emerald-400">{t('worked')}</span>
        : <span className="text-red-400">{t('failed: {error}', { error: job.last_error })}</span>}
    </>
  );
}

export function TasksPage() {
  const { data: info, error, load } = usePolled('/system/info?checks=false');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(null);
  const runNow = async (job) => {
    setBusy(true);
    setFailed(null);
    try {
      await api(`/system/jobs/${job.key}/run`, { method: 'POST' });
      // Give a quick one time to finish before showing how it went.
      await new Promise((r) => setTimeout(r, 1500));
      await load();
    } catch (err) {
      setFailed(err.message);
    } finally {
      setBusy(false);
    }
  };
  if (!info) return <div className="max-w-4xl"><Waiting error={error} /></div>;
  return (
    <div className="max-w-4xl space-y-6">
      {(failed || error) && <p role="alert" className="text-sm text-red-400">{failed || error}</p>}
      <section className="card space-y-3" aria-labelledby="tasks-title">
        <div className="flex items-center gap-2">
          <h2 id="tasks-title" className="mr-auto text-lg font-medium">{t('Tasks')}</h2>
          <button type="button" className="btn-quiet" disabled={busy} onClick={load}>{t('Refresh')}</button>
        </div>
        <p className="text-sm text-zinc-400">{t('What Requestarr does by itself, how often, and when each last ran and runs next.')}</p>
        <ul aria-label={t('Tasks')} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
          {info.jobs.map((job) => (
            <li key={job.key} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2">
              <div className="mr-auto min-w-0 space-y-0.5">
                <p>
                  {job.label} <span className="text-xs text-zinc-400">· <span>{every(job.every_seconds)}</span></span>
                </p>
                <p className="text-xs text-zinc-400">
                  {t('Last run:')} <LastRun job={job} update={info.update} />
                  {job.on && <> · {t('Next: {when}', { when: when(job.next_at) })}</>}
                </p>
              </div>
              <button type="button" className="btn-quiet" disabled={busy || job.running}
                onClick={() => runNow(job)} aria-label={t('Run now: {name}', { name: job.label })}>{t('Run now')}</button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

// --- System > Updates ----------------------------------------------------------

function Release({ release }) {
  return (
    <li className="space-y-2 py-4">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="font-medium">Requestarr {release.version}</h3>
        {release.published_at && <span className="text-sm text-zinc-400">{day(release.published_at)}</span>}
        {/* Listed only while this server runs a beta itself. */}
        {release.prerelease && (
          <span className="rounded-full border border-zinc-600 px-2 py-0.5 text-xs font-medium text-zinc-300">{t('Beta')}</span>
        )}
        {release.running && (
          <span className="rounded-full bg-zinc-800 px-2 py-0.5 text-xs font-medium text-emerald-300">{t("You're on this one")}</span>
        )}
        {release.newer && (
          <span className="rounded-full border border-amber-500 px-2 py-0.5 text-xs font-medium text-amber-300">{t('New')}</span>
        )}
        <a href={release.url} target="_blank" rel="noreferrer" className="ml-auto text-sm text-amber-300 underline"
          aria-label={t('Requestarr {version} on GitHub', { version: release.version })}>
          {t('On GitHub')}
        </a>
      </div>
      <ReleaseNotes markdown={release.notes} />
    </li>
  );
}

export function UpdatesPage() {
  const { data, error, load } = usePolled('/system/updates');
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const act = async (work, done) => {
    setBusy(true);
    try {
      await work();
      await load();
      if (done) toast.done(done);
    } catch (err) {
      toast.failed(err.message);
    } finally {
      setBusy(false);
    }
  };
  if (!data) return <div className="max-w-4xl"><Waiting error={error} /></div>;
  const setChecking = (on) => act(() => api('/system/update', { method: 'PUT', body: { on } }));
  const lookNow = () => act(() => api('/system/update/check', { method: 'POST' }), t('Checked for new versions.'));
  return (
    <div className="max-w-4xl space-y-6">
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <section className="card space-y-3" aria-labelledby="updates-title">
        <h2 id="updates-title" className="text-lg font-medium">{t('Updates')}</h2>
        <p className="text-sm">
          {t('This server runs Requestarr {version}.', { version: data.current })} <UpdateLine update={data} here />
        </p>
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={data.on} disabled={busy} onChange={(e) => setChecking(e.target.checked)} />
            {t('Look for new versions once a day')}
          </label>
          {data.on && (
            <button type="button" className="btn-quiet" disabled={busy} onClick={lookNow}>{t('Look now')}</button>
          )}
        </div>
        <p className="text-xs text-zinc-500">
          {t("Looking asks GitHub for Requestarr's releases. Nothing about this server or its people is sent.")}
        </p>
        {data.newer && (
          <div className="space-y-2 rounded-md border border-zinc-800 p-3 text-sm">
            <p>{t('Requestarr never updates itself. Update its container the usual way, for example:')}</p>
            <pre className="overflow-x-auto rounded-sm bg-zinc-900 p-2 font-mono text-xs"><code>docker compose pull && docker compose up -d</code></pre>
            <a href={`${GUIDE}/install`} target="_blank" rel="noreferrer" className="text-amber-300 underline">{t('How to update')}</a>
          </div>
        )}
      </section>
      <section className="card space-y-1" aria-labelledby="versions-title">
        <h2 id="versions-title" className="text-lg font-medium">{t('Versions')}</h2>
        {!data.on && <p className="text-sm text-zinc-400">{t('Turn on looking for new versions to see every version here.')}</p>}
        {data.on && data.releases.length === 0 && (
          <p className="text-sm text-zinc-400">
            {data.checked_at ? t('No versions out yet.') : t('Not checked for new versions yet.')}
          </p>
        )}
        {data.releases.length > 0 && (
          <ul aria-label={t('Versions')} className="divide-y divide-zinc-800">
            {data.releases.map((r) => <Release key={r.version} release={r} />)}
          </ul>
        )}
        <p className="pt-2 text-sm">
          <a href={data.page} target="_blank" rel="noreferrer" className="text-amber-300 underline">{t('Every release on GitHub')}</a>
        </p>
      </section>
    </div>
  );
}
