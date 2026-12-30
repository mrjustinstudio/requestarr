import { useState } from 'react';
import { api } from '../api.js';
import { formatsFor, savedChoice } from '../books.js';
import { askBody, askedNotice } from '../unlisted.js';
import FormatChoice from './FormatChoice.jsx';
import { t } from '../i18n.js';

// "Can't find it? Ask for it", under a book search: the person types what
// they know and an admin finds the book. `words` is what they searched for.
export function AskForBook({ words, onDone }) {
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState({ title: '', author: '', series: '', ref: '', note: '' });
  const [choice, setChoice] = useState(savedChoice);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (name) => (e) => setValues((v) => ({ ...v, [name]: e.target.value }));

  if (!open) {
    return (
      <button type="button" className="btn-quiet h-11" onClick={() => { setValues((v) => ({ ...v, title: words })); setOpen(true); }}>
        {t("Can't find it? Ask for it")}
      </button>
    );
  }

  const send = async (e) => {
    e.preventDefault();
    if (!values.title.trim() || !values.author.trim()) {
      setError(t("Type the book's title and who wrote it."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const req = await api('/requests/unlisted', { method: 'POST', body: askBody({ ...values, formats: formatsFor(choice) }) });
      setOpen(false);
      onDone(askedNotice(req));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={send} aria-label={t('Ask for a book')} className="card max-w-2xl space-y-3">
      <div>
        <h3 className="font-medium">{t('Ask for a book')}</h3>
        <p className="text-sm text-zinc-400">{t('An admin will look for it and tell you either way.')}</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm text-zinc-300">
          {t('Title')}
          <input className="field mt-1" maxLength={300} autoFocus value={values.title} onChange={set('title')} />
        </label>
        <label className="block text-sm text-zinc-300">
          {t('Author')}
          <input className="field mt-1" maxLength={200} value={values.author} onChange={set('author')} />
        </label>
        <label className="block text-sm text-zinc-300">
          {t('Series (optional)')}
          <input className="field mt-1" maxLength={200} value={values.series} onChange={set('series')} />
        </label>
        <label className="block text-sm text-zinc-300">
          {t('Link or ISBN (optional)')}
          <input className="field mt-1" maxLength={500} value={values.ref} onChange={set('ref')} />
        </label>
      </div>
      <label className="block text-sm text-zinc-300">
        {t('Anything else? (optional)')}
        <textarea className="field mt-1" rows={2} maxLength={500} value={values.note} onChange={set('note')} />
      </label>
      <FormatChoice value={choice} onChange={setChoice} disabled={busy} />
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex gap-2">
        <button className="btn h-10" disabled={busy}>{t('Ask for it')}</button>
        <button type="button" className="btn-quiet h-10" onClick={() => setOpen(false)}>{t('Never mind')}</button>
      </div>
    </form>
  );
}
