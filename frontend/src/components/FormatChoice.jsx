import { FORMAT_CHOICES } from '../books.js';

// Ebook, Audiobook or Both, as three buttons that act as one choice. ``fill``
// takes the whole width, for a card.
export default function FormatChoice({ value, onChange, disabled = false, label = 'Format', fill = false }) {
  const move = (e) => {
    const i = FORMAT_CHOICES.findIndex(([k]) => k === value);
    let next = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = FORMAT_CHOICES[(i + 1) % FORMAT_CHOICES.length][0];
    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = FORMAT_CHOICES[(i + FORMAT_CHOICES.length - 1) % FORMAT_CHOICES.length][0];
    if (next) {
      e.preventDefault();
      onChange(next);
      e.currentTarget.parentElement.querySelector(`[data-choice="${next}"]`)?.focus();
    }
  };
  return (
    <div role="radiogroup" aria-label={label} className={`${fill ? 'flex' : 'inline-flex'} rounded-md border border-zinc-700 p-0.5 text-sm`}>
      {FORMAT_CHOICES.map(([k, word]) => (
        <button key={k} type="button" role="radio" data-choice={k} aria-checked={value === k} disabled={disabled}
          tabIndex={value === k ? 0 : -1} onKeyDown={move} onClick={() => onChange(k)}
          className={`min-h-[40px] rounded-sm ${fill ? 'min-w-0 flex-1 px-1 text-xs sm:text-sm' : 'px-3'} ${value === k ? 'bg-zinc-700 text-amber-400' : 'text-zinc-300'}`}>
          {word}
        </button>
      ))}
    </div>
  );
}
