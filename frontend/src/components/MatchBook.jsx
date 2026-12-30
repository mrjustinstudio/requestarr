import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { FORMAT_LABEL, seriesLine } from '../books.js';
import { onceShown } from '../searching.js';
import { GreyRows, SearchButton, SearchSays } from './Searching.jsx';
import { t } from '../i18n.js';
import { imageSrc } from '../pictures.js';

// An admin finds the book someone asked for: search, then press the right
// one. The request becomes a normal one for it and goes to Bindarr.
export function MatchBook({ r, onDone, onCancel }) {
  const [words, setWords] = useState(`${r.title} ${r.author || ''}`.trim());
  const [results, setResults] = useState(null);
  const [searching, setSearching] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState(''); // the words last searched for
  const turn = useRef(0);

  // Only the newest search's answer is shown.
  const search = (what) => {
    if (what.trim().length < 2) return;
    const mine = ++turn.current;
    const began = Date.now();
    setSearching(what);
    setAsked(what);
    setResults(null);
    setError(null);
    const done = (found, problem) => onceShown(began, () => {
      if (mine !== turn.current) return;
      setSearching(null);
      setResults(found);
      setError(problem);
    });
    api(`/search?kind=book&q=${encodeURIComponent(what.trim())}&keep=false`).then((f) => done(f, null), (e) => done(null, e.message));
  };

  const first = useRef(words);
  useEffect(() => {
    search(first.current);
    return () => { turn.current += 1; };
  }, []);

  // "Nothing found" goes as soon as the words change.
  const type = (next) => {
    setWords(next);
    if (searching) return;
    setError(null);
    if (results?.length === 0) setResults(null);
  };

  const pick = async (book) => {
    setBusy(true);
    setError(null);
    try {
      onDone(await api(`/requests/${r.id}/match`, { method: 'POST', body: { provider: book.provider, foreign_id: book.foreign_id } }));
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3 rounded-md border border-zinc-800 p-3">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); search(words); }}>
        <input className="field min-w-0 flex-1" aria-label={t('Find the book for {title}', { title: r.title })} value={words} onChange={(e) => type(e.target.value)} />
        <SearchButton searching={searching === words} disabled={words.trim().length < 2} className="btn h-10" />
      </form>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <SearchSays searching={searching} found={results?.length} words={asked} />
      {searching && <GreyRows />}
      {results && results.length > 0 && (
        <ul className="divide-y divide-zinc-800">
          {results.map((b) => (
            <li key={`${b.provider}-${b.foreign_id}`} className="flex items-center gap-3 py-2">
              {b.poster
                ? <img src={imageSrc(b.poster)} alt="" loading="lazy" className="aspect-[2/3] w-10 shrink-0 rounded-sm object-cover" />
                : <div className="aspect-[2/3] w-10 shrink-0 rounded-sm bg-zinc-800" aria-hidden="true" />}
              <div className="min-w-0 flex-1">
                <div className="line-clamp-2 text-sm font-medium">{b.title}</div>
                <div className="text-xs text-zinc-400">{[b.author && t('by {author}', { author: b.author }), b.year, seriesLine(b)].filter(Boolean).join(' · ')}</div>
                {b.formats.filter((f) => f.state === 'available').map((f) => (
                  <div key={f.format} className="text-xs text-zinc-400">{t('{format}: On the server', { format: FORMAT_LABEL[f.format] })}</div>
                ))}
              </div>
              <button type="button" className="btn-card h-10 shrink-0" disabled={busy}
                aria-label={b.author ? t("It's {title} by {author}", { title: b.title, author: b.author }) : t("It's {title}", { title: b.title })} onClick={() => pick(b)}>
                {t('This one')}
              </button>
            </li>
          ))}
        </ul>
      )}
      <button type="button" className="btn-quiet h-10" onClick={onCancel}>{t('Close')}</button>
    </div>
  );
}
