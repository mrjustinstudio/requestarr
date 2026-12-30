import { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router';
import { withBase } from '../base.js';
import { t } from '../i18n.js';

// TMDB's API terms: apps that use it show its logo (smaller than their own)
// and this notice in their About or Credits section, word for word. The
// About card on My account has both, always shown; pages that show TMDB's
// data carry the logo and an "i" that opens the same notice.
export const TMDB_NOTICE =
  'This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.';

// TMDB's official logo, unchanged (frontend/public/tmdb.svg).
export function TmdbLogo({ className = 'h-2.5' }) {
  return <img src={withBase('/tmdb.svg')} alt="TMDB" className={`block w-auto ${className}`} />;
}

// The logo, then an "i" that opens a small note: where this page's data
// comes from, the notice, and a link to About. ``side`` places the note
// (left-aligned by default). The button's tap area is 44 px; the ring is smaller.
export default function TmdbCredit({ what, side = 'left-0', className = '' }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const id = useId();

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') setOpen(false);
    };
    const onDown = (e) => {
      if (box.current && !box.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [open]);

  return (
    <div ref={box} className={`relative flex items-center ${className}`}>
      <TmdbLogo />
      <button type="button" aria-label={t('Where this comes from')} aria-expanded={open} aria-controls={id}
        className="group -my-3 grid h-11 w-11 shrink-0 place-items-center rounded-full"
        onClick={() => setOpen((v) => !v)}>
        <span aria-hidden="true"
          className="grid h-5 w-5 place-items-center rounded-full border border-zinc-500 font-serif text-[11px] font-bold italic text-zinc-300 group-hover:border-amber-400 group-hover:text-amber-400">
          i
        </span>
      </button>
      {open && (
        <div id={id}
          className={`absolute top-full z-30 mt-1 w-72 max-w-[calc(100vw-2rem)] space-y-2 rounded-lg border border-zinc-700 bg-zinc-900 p-3 text-left text-xs leading-5 text-zinc-300 shadow-lg ${side}`}>
          <p>{what}</p>
          <p>{TMDB_NOTICE}</p>
          <Link to="/account#about" className="inline-block text-amber-400 underline" onClick={() => setOpen(false)}>
            {t('About and credits')}
          </Link>
        </div>
      )}
    </div>
  );
}
