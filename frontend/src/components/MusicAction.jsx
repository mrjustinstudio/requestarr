import { Link } from 'react-router';
import { titlePath } from '../kinds.js';
import { albumState } from '../music.js';
import { t } from '../i18n.js';

// An album's button, or where it stands: Request (none of it here, or only
// some of its tracks), Notify me (someone else asked), or what's true. An
// artist's card opens their page instead.
export default function MusicAction({ item, busy, onRequest, className = 'h-10 min-w-0 flex-1', card = true }) {
  const look = card ? 'btn-card' : 'btn';
  const said = (word) => (
    <span className={`flex items-center justify-center rounded-md bg-zinc-800 px-2 text-center text-sm font-medium text-zinc-400 ${className}`}>
      {word}
    </span>
  );
  if (item.scope === 'artist') {
    return (
      <Link to={titlePath(item)} className={`${look} flex items-center justify-center ${className}`}
        aria-label={t('See the albums of {name}', { name: item.title })}>
        {t('See albums')}
      </Link>
    );
  }
  if (item.state === 'available') return said(albumState(item));
  if (item.mine) return said(t('Requested'));
  if (item.joinable) {
    return (
      <button className={`${look} ${className}`} disabled={busy} aria-label={t('Notify me about {title}', { title: item.title })}
        onClick={() => onRequest(item)}>
        {t('Notify me')}
      </button>
    );
  }
  if (item.state === 'none' || item.state === 'partial') {
    return (
      <button className={`${look} ${className}`} disabled={busy} aria-label={t('Request {title}', { title: item.title })}
        onClick={() => onRequest(item)}>
        {t('Request')}
      </button>
    );
  }
  return said(albumState(item));
}
