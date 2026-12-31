import { useEffect, useLayoutEffect, useRef } from 'react';
import { canEmbed, trailerKey } from '../trailer.js';
import { t } from '../i18n.js';

// A trailer in a pop-up: YouTube's privacy-enhanced player, Play on YouTube
// and Close. Esc, Close or a click outside closes it, and focus goes back to
// the button that opened it.
export default function TrailerDialog({ title, url, onClose }) {
  const key = canEmbed() ? trailerKey(url) : null;
  const closeButton = useRef(null);
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  });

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

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4" onClick={() => close.current()}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('Trailer: {title}', { title })}
        className="w-full max-w-4xl space-y-3"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="min-w-0 flex-[1_1_12rem] truncate text-lg font-semibold text-zinc-100">{title}</h2>
          <a className="btn-quiet inline-flex h-11 items-center" href={url} target="_blank" rel="noreferrer">
            {t('Play on YouTube')}
          </a>
          <button ref={closeButton} type="button" className="btn-quiet h-11" onClick={() => close.current()}>
            {t('Close')}
          </button>
        </div>
        {key ? (
          <div className="aspect-video w-full overflow-hidden rounded-lg bg-black">
            {/* credentialless: the page's embedder policy needs it (canEmbed). */}
            <iframe
              credentialless
              className="h-full w-full"
              src={`https://www.youtube-nocookie.com/embed/${key}?autoplay=1&rel=0`}
              title={t('Trailer: {title}', { title })}
              referrerPolicy="strict-origin-when-cross-origin"
              allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
              allowFullScreen
            />
          </div>
        ) : (
          <p className="text-sm text-zinc-300">{t('This trailer can only play on YouTube.')}</p>
        )}
      </div>
    </div>
  );
}
