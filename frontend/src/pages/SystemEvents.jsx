import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { AREAS, eventText } from '../eventText.js';
import { t } from '../i18n.js';
import { dateTimeText } from '../dates.js';
import { LoadingLines } from '../components/PageStates.jsx';

// System > Events (DESIGN-RULES.md, B4): what happened and who did it,
// newest first. The server keeps a code for each event ("user.add"); the
// words are in eventText.js, in the reader's language. Kept 90 days; a
// removed profile's name has already been taken out on the server.

function readEvents(area, before) {
  const params = new URLSearchParams();
  if (area) params.set('area', area);
  if (before) params.set('before', String(before));
  const query = params.toString();
  return api(`/system/events${query ? `?${query}` : ''}`);
}

function when(iso) {
  return dateTimeText(iso);
}

let loads = 0;

export default function EventsPage() {
  const [area, setArea] = useState('');
  // The last answer, with the area it answers, so picking another area
  // shows "Loading…" at once rather than the old list. ``load`` tells one
  // fresh list from the next, so older events go only on the list they
  // follow.
  const [answer, setAnswer] = useState({ key: null, load: 0, rows: null, more: false, days: 90, error: null });
  // The list Show older is loading for, if any.
  const [busyLoad, setBusyLoad] = useState(null);

  useEffect(() => {
    let live = true;
    const load = ++loads;
    readEvents(area)
      .then((d) => live && setAnswer({ key: area, load, rows: d.events, more: d.more, days: d.kept_days, error: null }))
      .catch((err) => live && setAnswer({ key: area, load, rows: null, more: false, days: 90, error: err.message }));
    return () => {
      live = false;
    };
  }, [area]);

  const current = answer.key === area;
  const rows = current ? answer.rows : null;
  const error = current ? answer.error : null;
  const { more, days } = answer;

  const older = async () => {
    const { load } = answer;
    setBusyLoad(load);
    try {
      const d = await readEvents(area, rows[rows.length - 1].id);
      // Dropped when another list came meanwhile.
      setAnswer((now) =>
        now.load === load && now.rows ? { ...now, rows: [...now.rows, ...d.events], more: d.more, error: null } : now,
      );
    } catch (err) {
      setAnswer((now) => (now.load === load ? { ...now, error: err.message } : now));
    } finally {
      setBusyLoad((now) => (now === load ? null : now));
    }
  };

  return (
    <section className="card space-y-3" aria-labelledby="events-title">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="events-title" className="mr-auto text-lg font-semibold">{t('Events')}</h2>
        <select className="field w-auto" aria-label={t('Show')} value={area} onChange={(e) => setArea(e.target.value)}>
          {AREAS.map(([value, label]) => (
            <option key={value} value={value}>{t(label)}</option>
          ))}
        </select>
      </div>
      <p className="text-sm text-zinc-400">
        {t('What admins and others changed, newest first. Events are kept {days} days. When a user is deleted, their name comes out of every event.', { days })}
      </p>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {!rows && !error && <LoadingLines count={5} />}
      {rows && rows.length === 0 && <p className="text-sm text-zinc-400">{t('Nothing has happened yet.')}</p>}
      {rows && rows.length > 0 && (
        // The roles keep it a table for screen readers while phones stack
        // its rows (display: block drops that in some browsers).
        <table role="table" aria-labelledby="events-title" className="block w-full text-left text-sm md:table">
          <thead role="rowgroup" className="hidden text-xs text-zinc-400 md:table-header-group">
            <tr role="row" className="border-b border-zinc-800">
              <th role="columnheader" scope="col" className="py-2 pr-3 font-medium">{t('Time')}</th>
              <th role="columnheader" scope="col" className="py-2 font-medium">{t('What happened')}</th>
            </tr>
          </thead>
          <tbody role="rowgroup" className="block divide-y divide-zinc-800 md:table-row-group">
            {rows.map((e) => (
              <tr role="row" key={e.id} className="block py-2 align-top md:table-row md:py-0">
                <td role="cell" className="block whitespace-nowrap pr-3 text-xs text-zinc-400 md:table-cell md:py-2">{when(e.at)}</td>
                <td role="cell" className="block break-words md:table-cell md:py-2">{eventText(e)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {more && rows && (
        <button type="button" className="btn-quiet" disabled={busyLoad === answer.load} onClick={older}>{t('Show older')}</button>
      )}
    </section>
  );
}
