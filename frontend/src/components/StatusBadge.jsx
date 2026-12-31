import BookOpen from 'lucide-react/icons/book-open';
import Calendar from 'lucide-react/icons/calendar';
import Check from 'lucide-react/icons/check';
import CircleDashed from 'lucide-react/icons/circle-dashed';
import Clock from 'lucide-react/icons/clock';
import Contrast from 'lucide-react/icons/contrast';
import Download from 'lucide-react/icons/download';
import Gamepad2 from 'lucide-react/icons/gamepad-2';
import Package from 'lucide-react/icons/package';
import Play from 'lucide-react/icons/play';
import TriangleAlert from 'lucide-react/icons/triangle-alert';
import X from 'lucide-react/icons/x';
import { badgeLook, badgeNote, barFor } from '../badges.js';
import { t } from '../i18n.js';

// The status badge's icons, at the approved mock-up's 2.2 px line. Searching
// has a pulsing dot instead.
const ICON = {
  clock: Clock,
  check: Check,
  cal: Calendar,
  down: Download,
  box: Package,
  play: Play,
  book: BookOpen,
  pad: Gamepad2,
  half: Contrast,
  x: X,
  gap: CircleDashed,
  warn: TriangleAlert,
};

function BadgeIcon({ name }) {
  const Icon = ICON[name];
  if (!Icon) return null;
  // Play is a filled triangle with no outline, as before.
  if (name === 'play') return <Icon stroke="none" fill="currentColor" aria-hidden="true" />;
  return <Icon strokeWidth={2.2} aria-hidden="true" />;
}

// A request's or card's status: a coloured pill with an icon and a word.
// `over` sits it at the top left of a poster (the poster's box needs
// `relative`); without it, it sits in the line like any text.
export default function StatusBadge({ kind, badge, over = false, className = '' }) {
  const look = badge && badgeLook(kind, badge.stage, badge.on);
  if (!look) return null;
  return (
    <span className={`status-badge ${over ? 'status-badge-over' : ''} ${className}`} title={look.label}
      style={{ background: look.bg, color: look.fg, ...(look.border ? { border: `1.5px solid ${look.border}` } : {}) }}>
      {look.dot ? (
        <span className="status-dot" aria-hidden="true" />
      ) : (
        <BadgeIcon name={look.icon} />
      )}
      <span className="status-label">{look.label}</span>
    </span>
  );
}

// Under a card's own line: a download's bar with its percent and time left
// (or a show's episode), or the badge's short note ("Out Mar 14", "3 of 10
// episodes"). Nothing for the other badges.
export function BadgeProgress({ badge, className = '' }) {
  const bar = barFor(badge);
  if (bar) {
    return (
      <div className={className}>
        <div className="status-bar" role="progressbar" aria-label={t('Download progress')} aria-valuenow={bar.percent}
          aria-valuemin={0} aria-valuemax={100}>
          <i style={{ width: `${bar.percent}%` }} />
        </div>
        <div className="mt-1 flex justify-between text-xs text-zinc-400 tabular-nums">
          <span>{bar.percent}%</span>
          <span>{bar.right}</span>
        </div>
      </div>
    );
  }
  const note = badgeNote(badge);
  return note ? <p className={`text-xs text-zinc-400 ${className}`}>{note}</p> : null;
}
