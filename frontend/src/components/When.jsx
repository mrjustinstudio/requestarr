import { asDate, dateTimeText, whenText } from '../dates.js';

// When something happened, the same on every page: "2 hours ago" for the
// last day, else "Dec 29, 2026", with the exact time on hover.
export default function When({ at }) {
  const date = at || at === 0 ? asDate(at) : null;
  if (!date || Number.isNaN(date.getTime())) return null;
  return (
    <time dateTime={date.toISOString()} title={dateTimeText(date)}>
      {whenText(date)}
    </time>
  );
}
