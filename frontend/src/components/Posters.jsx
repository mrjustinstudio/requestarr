import { useCallback, useEffect, useRef, useState } from 'react';
import ChevronLeft from 'lucide-react/icons/chevron-left';
import ChevronRight from 'lucide-react/icons/chevron-right';
import { t } from '../i18n.js';

// Poster rows and grids that size their posters to the room they have
// (see .posters in index.css): about 3 across on a phone up to about 12 at
// 2,560 px. `small` is for rows of people's photos.

function boxClass(small) {
  return small ? 'posters posters-small' : 'posters';
}

export function PosterGrid({ small = false, className = '', children }) {
  return (
    <div className={boxClass(small)}>
      <ul className={`poster-grid ${className}`}>{children}</ul>
    </div>
  );
}

function Chevron({ left }) {
  const Arrow = left ? ChevronLeft : ChevronRight;
  return <Arrow size={24} strokeWidth={2.5} aria-hidden="true" />;
}

// A row that scrolls sideways. With a mouse, arrows show at its ends while
// the pointer is over it (or one has keyboard focus); each click moves one
// screen of posters. Touch screens swipe and get no arrows.
export function PosterRow({ label, small = false, children }) {
  const ref = useRef(null);
  const [ends, setEnds] = useState({ start: true, end: true });

  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const start = el.scrollLeft <= 1;
    const end = el.scrollLeft + el.clientWidth >= el.scrollWidth - 1;
    setEnds((was) => (was.start === start && was.end === end ? was : { start, end }));
  }, []);

  // After every render (posters may have come or gone) and on resize.
  useEffect(() => {
    measure();
  });
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, [measure]);

  const move = (dir) => {
    const el = ref.current;
    if (!el) return;
    const first = el.firstElementChild;
    const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
    const step = first ? first.getBoundingClientRect().width + gap : el.clientWidth;
    const count = Math.max(1, Math.floor((el.clientWidth + gap) / step));
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    el.scrollBy({ left: dir * count * step, behavior: still ? 'auto' : 'smooth' });
  };

  const arrow = (dir) => (
    <button type="button" aria-label={dir < 0 ? t('Scroll {label} left', { label }) : t('Scroll {label} right', { label })} onClick={() => move(dir)}
      className={`poster-arrow absolute z-10 hidden h-11 w-11 items-center justify-center rounded-full border border-zinc-700 bg-zinc-900/90 text-zinc-100 opacity-0 shadow-lg transition-opacity hover:border-amber-400 hover:text-amber-300 focus-visible:opacity-100 group-hover/row:opacity-100 [@media(hover:hover)_and_(pointer:fine)]:flex ${
        dir < 0 ? 'left-1' : 'right-1'
      }`}>
      <Chevron left={dir < 0} />
    </button>
  );

  return (
    <div className={`group/row relative ${boxClass(small)}`}>
      <ul ref={ref} className="poster-row" onScroll={measure}>
        {children}
      </ul>
      {!ends.start && arrow(-1)}
      {!ends.end && arrow(1)}
    </div>
  );
}
