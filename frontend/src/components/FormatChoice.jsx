import { FORMAT_CHOICES } from '../books.js';
import { t } from '../i18n.js';

// Ebook, Audiobook or Both, as three buttons that act as one choice. ``fill``
// takes the whole width, for a card (on a narrow card a word too long for
// its button ends in "…", as on the book cards). ``choices`` ([value, word] pairs) puts
// other choices in the same switch, such as Appearance on My account.
export default function FormatChoice({ value, onChange, disabled = false, label = t('Format'), fill = false, choices = FORMAT_CHOICES }) {
  const move = (e) => {
    const i = choices.findIndex(([k]) => k === value);
    let next = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = choices[(i + 1) % choices.length][0];
    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = choices[(i + choices.length - 1) % choices.length][0];
    if (next) {
      e.preventDefault();
      onChange(next);
      e.currentTarget.parentElement.querySelector(`[data-choice="${next}"]`)?.focus();
    }
  };
  return (
    <div role="radiogroup" aria-label={label} className={`${fill ? 'flex' : 'inline-flex'} rounded-md border border-zinc-700 p-0.5 text-sm`}>
      {choices.map(([k, word]) => (
        <button key={k} type="button" role="radio" data-choice={k} aria-checked={value === k} disabled={disabled}
          tabIndex={value === k ? 0 : -1} onKeyDown={move} onClick={() => onChange(k)} title={fill ? t(word) : undefined}
          className={`min-h-[40px] rounded-sm ${fill ? 'min-w-0 flex-1 truncate px-1 text-xs tracking-tight sm:text-sm sm:tracking-normal' : 'px-3'} ${value === k ? 'bg-zinc-700 text-amber-400' : 'text-zinc-300'}`}>
          {t(word)}
        </button>
      ))}
    </div>
  );
}
