import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import { FORMAT_CHOICES, bookKinds, formatsFor, formatsKey, formatsLine, requestWord, seriesLine, startChoice } from '../books.js';
import { KindIcon } from './KindIcon.jsx';
import StatusBadge, { BadgeProgress } from './StatusBadge.jsx';
import PlayLink from './PlayLink.jsx';
import { JOIN_HINT, authorPath, canTick, titlePath } from '../kinds.js';
import { N, labels, t, tp } from '../i18n.js';
import { LoadingLines } from './PageStates.jsx';
import { imageSrc } from '../pictures.js';

const STATE_LABEL = labels({ available: N('On the server'), requested: N('Requested'), downloading: N('Downloading') });

// The year (and series or pages), then what's here already, green when
// it's on the server.
function YearLine({ parts, book }) {
  const there = formatsLine(book);
  const lead = parts.filter(Boolean).join(' · ');
  if (!lead && !there) return null;
  const green = book.formats.every((f) => f.state === 'available' || f.state === 'none');
  return (
    <>
      {lead && <p className="text-sm text-zinc-500">{lead}</p>}
      {there && <p className={`text-sm font-medium ${green ? 'text-emerald-400' : 'text-zinc-300'}`}>{there}</p>}
    </>
  );
}

// "by" and each author, opening their page.
function Authors({ book }) {
  if (!book.authors?.length) return book.author ? <p className="truncate text-sm text-zinc-400">{t('by {author}', { author: book.author })}</p> : null;
  return (
    <p className="truncate text-sm text-zinc-400">
      {t('by {author}', {
        author: (
          <>
            {book.authors.map((a, i) => (
              <span key={a}>
                {i > 0 && ', '}
                <Link to={authorPath(a)} className="text-amber-400 underline">{a}</Link>
              </span>
            ))}
          </>
        ),
      })}
    </p>
  );
}

function Cover({ src, className = '' }) {
  return (
    <div className={`relative shrink-0 bg-zinc-800 ${className}`}>
      {src && <img src={imageSrc(src)} alt="" loading="lazy" className="absolute inset-0 h-full w-full object-cover" />}
    </div>
  );
}

// Ebook, Audiobook or Both as one switch. A pick that needs a format already
// on the server or asked for is greyed out.
export function FormatSwitch({ item, value, onChange, disabled }) {
  const free = new Set(item.formats.filter(canTick).map((f) => f.format));
  return (
    <div role="radiogroup" aria-label={t('Format of {title}', { title: item.title })}
      className="grid grid-cols-3 gap-0.5 rounded-md bg-zinc-950 p-0.5 font-medium">
      {FORMAT_CHOICES.map(([v, text]) => {
        const ok = formatsFor(v).every((f) => free.has(f));
        const on = value === v;
        return (
          <button key={v} type="button" role="radio" aria-checked={on} aria-label={t('{format} of {title}', { format: t(text), title: item.title })}
            disabled={!ok || disabled}
            className={`truncate rounded-sm px-0.5 py-1.5 text-xs tracking-tight sm:px-2 sm:text-sm sm:tracking-normal ${on ? 'bg-zinc-700 text-amber-400' : 'text-zinc-400 hover:text-zinc-200'} disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-zinc-400`}
            onClick={() => onChange(v)}>
            {t(text)}
          </button>
        );
      })}
    </div>
  );
}

// A book's format switch, then Request (or where it stands when nothing can
// be asked for) with ``after`` beside it. The switch starts on Both, or on
// the one format still missing. ``short`` says just "Request", for a narrow row.
export function BookRequest({ item, busy, onRequest, after = null, short = false, kindIcon = false }) {
  const [choice, setChoice] = useState(() => startChoice(item));
  const open = item.formats.some(canTick);
  const word = requestWord(item, choice);
  const notify = word === t('Notify me');
  let main = null;
  if (open) {
    main = (
      <button className="btn row-btn" disabled={busy}
        aria-label={notify ? t('Notify me about {title}', { title: item.title }) : t('Request {title}', { title: item.title })}
        onClick={() => onRequest(item, { formats: formatsFor(choice) })}>
        {short && !notify ? t('Request') : word}
      </button>
    );
  } else if (STATE_LABEL[item.state]) {
    main = (
      <span className="row-btn flex items-center justify-center rounded-md bg-zinc-800 px-3 text-center text-sm font-medium text-zinc-400">
        {STATE_LABEL[item.state]}
      </span>
    );
  }
  return (
    <div className="space-y-2">
      {open && <FormatSwitch item={item} value={choice} onChange={setChoice} disabled={busy} />}
      {open && item.formats.some((f) => f.joinable) && <p className="text-xs text-zinc-500">{t(JOIN_HINT)}</p>}
      {(main || after || kindIcon) && (
        <div className="flex flex-wrap items-center gap-2">
          {kindIcon && <KindIcon kinds={bookKinds(item, choice)} />}
          {main}
          {after}
        </div>
      )}
    </div>
  );
}

// The book's preview in a pop-out: cover, title, authors, year and pages,
// series, the whole description, and the same switch and Request as the
// card. What search knows shows at once; the book's page fills in the rest.
// Esc, Close or a click outside closes it, and focus goes back to the "i".
export function BookPreview({ item, busy, onClose, onRequest }) {
  const [page, setPage] = useState(null);
  const closeButton = useRef(null);
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    let live = true;
    api(`/book/${encodeURIComponent(item.provider)}/${encodeURIComponent(item.foreign_id)}`)
      .then((p) => {
        if (live) setPage(p);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [item.provider, item.foreign_id]);

  useEffect(() => {
    const opener = document.activeElement;
    closeButton.current?.focus();
    const onKey = (e) => {
      if (e.key === 'Escape') close.current();
    };
    document.addEventListener('keydown', onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = overflow;
      if (opener && typeof opener.focus === 'function') opener.focus();
    };
  }, []);

  const book = page ? { ...item, ...page } : item;
  const series = seriesLine(book);
  const path = titlePath(book);
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 sm:items-center sm:p-4"
      onClick={() => close.current()}>
      <div role="dialog" aria-modal="true" aria-label={t('About {title}', { title: book.title })}
        className="max-h-[92vh] w-full max-w-2xl overflow-y-auto rounded-t-xl border border-zinc-800 bg-zinc-900 p-5 sm:rounded-xl"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex gap-4">
          <Cover src={book.poster} className="aspect-[2/3] w-28 overflow-hidden rounded-md sm:w-36" />
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex items-start gap-2">
              <h2 className="min-w-0 flex-1 text-lg font-semibold text-zinc-100">{book.title}</h2>
              <button ref={closeButton} type="button" className="btn-quiet h-9 shrink-0" onClick={() => close.current()}>
                {t('Close')}
              </button>
            </div>
            <Authors book={book} />
            <YearLine parts={[book.year, book.pages ? tp(book.pages, '{n} page', '{n} pages') : null, book.publisher]} book={book} />
            {series && <p className="text-sm text-zinc-300">{series}</p>}
          </div>
        </div>
        <div className="mt-4">
          <BookRequest key={formatsKey(book)} item={book} busy={busy} onRequest={onRequest} kindIcon />
        </div>
        <p className="mt-4 whitespace-pre-line text-sm leading-6 text-zinc-300">{book.overview || t('No description.')}</p>
        {!page && <div className="mt-2"><LoadingLines label={t('Loading the rest…')} count={2} /></div>}
        {path && (
          <Link to={path} className="mt-4 inline-block text-sm text-amber-400 underline">
            {t("Open the book's page")}
          </Link>
        )}
      </div>
    </div>
  );
}

// A book in search: the cover at the top left, keeping its shape, then the title and
// an "i" for the preview, the authors, the year and series with what's here
// already, the Ebook / Audiobook / Both switch and Request. ``actions`` go
// beside Request; ``below`` goes under it (a report form).
export function BookCard({ item, busy, onRequest, actions = null, below = null }) {
  const [info, setInfo] = useState(false);
  const path = titlePath(item);
  return (
    <li className="card flex min-h-44 overflow-hidden p-0">
      {path ? (
        <Link to={path} aria-label={t('Open {title}', { title: item.title })} className="flex shrink-0 self-start">
          <Cover src={item.poster} className="aspect-[2/3] w-28 sm:w-32" />
        </Link>
      ) : (
        <Cover src={item.poster} className="aspect-[2/3] w-28 self-start sm:w-32" />
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-1 p-3 sm:p-4">
        <div className="flex items-start gap-2">
          <h3 className="line-clamp-2 min-w-0 flex-1 font-medium">
            {path ? <Link to={path} className="hover:underline">{item.title}</Link> : item.title}
          </h3>
          <button type="button" aria-label={t('About {title}', { title: item.title })} title={t('About this book')}
            className="-mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full border border-zinc-600 font-serif text-sm font-bold italic text-zinc-200 hover:border-amber-400 hover:text-amber-400"
            onClick={() => setInfo(true)}>
            i
          </button>
        </div>
        {item.badge && <div><StatusBadge kind="book" badge={item.badge} /></div>}
        <Authors book={item} />
        <YearLine parts={[item.year, seriesLine(item)]} book={item} />
        <BadgeProgress badge={item.badge} className="max-w-xs" />
        <PlayLink play={item.play} title={item.title} className="mt-1" />
        <div className="mt-auto pt-2">
          <BookRequest key={formatsKey(item)} item={item} busy={busy} onRequest={onRequest} after={actions} short={!!actions} kindIcon />
        </div>
        {below}
      </div>
      {info && (
        <BookPreview item={item} busy={busy} onClose={() => setInfo(false)}
          onRequest={(book, extra) => {
            setInfo(false);
            onRequest(book, extra);
          }} />
      )}
    </li>
  );
}
