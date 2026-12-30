import { Fragment } from 'react';
import { inlineParts, parseNotes } from '../notes.js';
import { t } from '../i18n.js';

// A release's notes from GitHub, drawn as plain headings, lists and
// paragraphs. React writes every word as text: nothing in them becomes HTML,
// and links show as their words.
function Inline({ text }) {
  return inlineParts(text).map((part, i) => {
    if (part.kind === 'bold') return <strong key={i}>{part.text}</strong>;
    if (part.kind === 'code') return <code key={i} className="rounded-sm bg-zinc-800 px-1 font-mono text-xs">{part.text}</code>;
    return <Fragment key={i}>{part.text}</Fragment>;
  });
}

export default function ReleaseNotes({ markdown }) {
  const blocks = parseNotes(markdown);
  if (blocks.length === 0) return <p className="text-sm text-zinc-400">{t('No notes for this version.')}</p>;
  return (
    <div className="max-w-[720px] space-y-2 text-sm">
      {blocks.map((b, i) => {
        if (b.kind === 'heading') {
          return <h4 key={i} className="pt-1 font-medium"><Inline text={b.text} /></h4>;
        }
        if (b.kind === 'list') {
          return (
            <ul key={i} className="list-disc space-y-1 pl-5">
              {b.items.map((item, j) => <li key={j}><Inline text={item} /></li>)}
            </ul>
          );
        }
        return <p key={i}><Inline text={b.text} /></p>;
      })}
    </div>
  );
}
