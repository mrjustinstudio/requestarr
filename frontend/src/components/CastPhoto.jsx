import { filmLook, initials } from '../people.js';
import { t } from '../i18n.js';
import { imageSrc } from '../pictures.js';

// A small badge in a photo's corner saying where it came from.
function SourceBadge({ from }) {
  if (from === 'plex') {
    return (
      <span title={t('Photo from Plex')} className="absolute bottom-1 right-1 grid h-[18px] w-5 place-items-center rounded-[5px] bg-[#1f1f1f] shadow-[0_1px_3px_rgba(0,0,0,.6)]">
        <svg viewBox="0 0 20 20" width="13" height="13" aria-hidden="true">
          <path d="M5 2.5h4.6l5.2 7.5-5.2 7.5H5l5.2-7.5z" fill="#e5a00d" />
        </svg>
        <span className="sr-only">{t('Photo from Plex')}</span>
      </span>
    );
  }
  if (from === 'tmdb' || from === 'wikimedia') {
    const tmdb = from === 'tmdb';
    return (
      <span title={tmdb ? t('Photo from TMDB') : t('Photo from Wikimedia Commons')}
        className={`absolute bottom-1 right-1 grid h-[18px] place-items-center rounded-[5px] px-1 text-[8px] font-extrabold tracking-[.3px] shadow-[0_1px_3px_rgba(0,0,0,.6)] ${
          tmdb ? 'bg-[linear-gradient(90deg,#90cea1,#01b4e4)] text-[#0d253f]' : 'bg-zinc-100 text-zinc-900'}`}>
        <span aria-hidden="true">{tmdb ? 'TMDB' : 'WIKI'}</span>
        <span className="sr-only">{tmdb ? t('Photo from TMDB') : t('Photo from Wikimedia Commons')}</span>
      </span>
    );
  }
  return null;
}

const HOLES = (fill) =>
  `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='13'%3E%3Crect x='3.5' y='3.5' width='7' height='6' rx='1.5' fill='${fill.replaceAll('#', '%23')}'/%3E%3C/svg%3E")`;

// Nobody has a photo of them: a strip of film with their initials, in a
// colour that stays theirs everywhere.
export function FilmStrip({ id, name, className = '' }) {
  const { strip, letters } = filmLook(id);
  const holes = HOLES('#09090b');
  return (
    <div aria-hidden="true" className={`rounded-md ${className}`}
      style={{
        background: `${holes} left top 2px/14px 13px repeat-y, ${holes} right top 2px/14px 13px repeat-y, ${strip}`,
        padding: '4px 15px',
      }}>
      <div className="grid h-full w-full place-items-center rounded-[3px] bg-[#18181b] text-2xl font-bold tracking-[1px]"
        style={{ color: letters }}>
        {initials(name)}
      </div>
    </div>
  );
}

// A cast member's picture: their photo (with where it came from, when the
// admin shows that) or their film strip. ``className`` sizes it.
export default function CastPhoto({ person, badges, className = 'aspect-[3/4] w-full' }) {
  if (!person.photo) return <FilmStrip id={person.id} name={person.name} className={className} />;
  return (
    <div className={`relative ${className}`}>
      <img src={imageSrc(person.photo)} alt="" loading="lazy" className="h-full w-full rounded-md object-cover" />
      {badges && <SourceBadge from={person.photo_from} />}
    </div>
  );
}
