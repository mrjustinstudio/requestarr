import { useState } from 'react';
import { api } from '../api.js';
import { requestedNotice } from '../kinds.js';
import { t } from '../i18n.js';

// "Ask for a YouTube channel", on Search: there's nothing to search, so the
// person pastes the channel's address, types its name, or both. An admin
// adds it in Pinchflat by hand.
export function AskForChannel({ onDone }) {
  const [open, setOpen] = useState(false);
  const [link, setLink] = useState('');
  const [name, setName] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  if (!open) {
    return (
      <button type="button" className="btn-quiet h-11" onClick={() => setOpen(true)}>
        {t('Ask for a YouTube channel')}
      </button>
    );
  }

  const send = async (e) => {
    e.preventDefault();
    const body = { kind: 'youtube' };
    if (link.trim()) body.link = link.trim();
    if (name.trim()) body.name = name.trim();
    if (!body.link && !body.name) {
      setError(t("Paste the channel's address, or type its name."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const req = await api('/requests', { method: 'POST', body });
      setOpen(false);
      setLink('');
      setName('');
      onDone(requestedNotice(req));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={send} aria-label={t('Ask for a YouTube channel')} className="card max-w-2xl space-y-3">
      <div>
        <h2 className="font-medium">{t('Ask for a YouTube channel')}</h2>
        <p className="text-sm text-zinc-400">
          {t("Paste the channel's address from YouTube, or type its name. An admin adds it by hand, and you'll hear when it's in.")}
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm text-zinc-300">
          {t("Channel's address")}
          <input className="field mt-1" maxLength={300} autoFocus inputMode="url" placeholder="https://www.youtube.com/@name"
            value={link} onChange={(e) => setLink(e.target.value)} />
        </label>
        <label className="block text-sm text-zinc-300">
          {t("Channel's name")}
          <input className="field mt-1" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex gap-2">
        <button className="btn h-10" disabled={busy}>{t('Ask for it')}</button>
        <button type="button" className="btn-quiet h-10" onClick={() => { setOpen(false); setError(null); }}>{t('Never mind')}</button>
      </div>
    </form>
  );
}
