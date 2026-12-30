import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { N, t } from '../i18n.js';
import { dateTimeText } from '../dates.js';
import { useConfirm } from '../confirm.js';
import { useSettingsForm } from '../settingsSave.js';
import { useToast } from '../toasts.js';
import EditDialog, { FieldGroup } from '../components/EditDialog.jsx';

// Settings, Webhooks (admins): alerts to Discord, Telegram, Slack, ntfy,
// Pushover, Gotify, Pushbullet or any address that takes JSON. Each target
// picks its alerts and gets each one once.

// The words are shown with t() (brands come out as they are).
const KINDS = [
  ['discord', 'Discord'],
  ['telegram', 'Telegram'],
  ['slack', 'Slack'],
  ['ntfy', 'ntfy'],
  ['pushover', 'Pushover'],
  ['gotify', 'Gotify'],
  ['pushbullet', 'Pushbullet'],
  ['webhook', N('Webhook')],
];
const KIND_WORD = Object.fromEntries(KINDS);
// Kinds whose address is a web address (the rest: a chat, a key or a tag).
const WEB = new Set(['discord', 'slack', 'ntfy', 'gotify', 'webhook']);

// Labels, words in placeholders and help are shown with t(); example
// addresses, keys and tokens stay as they are.
const ADDRESS = {
  discord: {
    label: N('Discord webhook address'),
    placeholder: 'https://discord.com/api/webhooks/…',
    help: N('In Discord: Server Settings, Integrations, Webhooks, New Webhook, pick the channel, then Copy Webhook URL.'),
  },
  ntfy: {
    label: N('ntfy address with the topic'),
    placeholder: 'https://ntfy.sh/your-topic',
    help: N('Your ntfy server and topic, like https://ntfy.sh/family-requests. Anyone who knows a topic on ntfy.sh can read it, so pick a long, odd name, or use your own server with a token.'),
  },
  telegram: {
    label: N('Chat ID'),
    placeholder: N('-1001234567890 or @your_channel'),
    help: N('Add your bot to the chat (or channel, as an admin) and send it a message. The chat ID is the "chat" "id" at api.telegram.org/bot<token>/getUpdates. A public channel can use its @name.'),
  },
  slack: {
    label: N('Incoming webhook address'),
    placeholder: 'https://hooks.slack.com/services/…',
    help: N('In Slack: Apps, Incoming Webhooks, Add to Slack, pick the channel, then copy the Webhook URL. A Mattermost incoming webhook works here too.'),
  },
  pushover: {
    label: N('User key (or group key)'),
    placeholder: 'uQiRzpo4DXghDmr9QzzfQu27cmVRsG',
    help: N('Your user key is at the top of pushover.net after you sign in. A group key sends to everyone in that group.'),
  },
  gotify: {
    label: N('Gotify server address'),
    placeholder: 'https://gotify.example.com',
    help: N('The address you open Gotify at. Make an application on its Apps page for the token.'),
  },
  pushbullet: {
    label: N('Channel tag (optional)'),
    placeholder: N('Leave empty for your own devices'),
    help: N('Empty sends to every device on the Pushbullet account. A channel you own sends to everyone who follows it.'),
    optional: true,
  },
  webhook: {
    label: N('Address to send JSON to'),
    placeholder: 'https://example.com/hook',
    help: N('Requestarr sends a POST with the JSON below. Home Assistant, n8n and most chat apps take these.'),
  },
};

const SECRET = {
  telegram: { label: N('Bot token'), placeholder: '123456789:AA…', needed: true, help: N('Make a bot with @BotFather in Telegram and paste the token it gives you.') },
  pushover: { label: N('Application API token'), placeholder: 'azGDORePK8gMaC0QOYAMyEEuzJnyUi', needed: true, help: N('Make an application at pushover.net/apps/build and paste its API token.') },
  gotify: { label: N('Application token'), placeholder: 'A…', needed: true },
  pushbullet: { label: N('Access token'), placeholder: 'o.…', needed: true, help: N("In Pushbullet: Settings, Account, Create Access Token.") },
  ntfy: { label: N('Access token (optional)'), placeholder: N('tk_… or user:password') },
  webhook: { label: N('Authorization header (optional)'), placeholder: 'Bearer …' },
};

function when(iso) {
  return dateTimeText(iso);
}

function blank(choices) {
  return {
    kind: 'discord',
    name: '',
    url: '',
    secret: '',
    template: choices?.default_template || '',
    events: (choices?.events || []).map((e) => e.event),
  };
}

export default function WebhooksSection() {
  const ask = useConfirm();
  const toast = useToast();
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null); // null, or { id?, ...values }: the edit window
  const [error, setError] = useState(null);
  const [formError, setFormError] = useState(null);
  const [formNote, setFormNote] = useState(null);
  const [notes, setNotes] = useState({}); // target id -> how its test went
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    api('/settings/webhooks')
      .then((d) => live && setData(d))
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, []);

  const put = (target) =>
    setData((d) => ({
      ...d,
      targets: d.targets.some((x) => x.id === target.id)
        ? d.targets.map((x) => (x.id === target.id ? target : x))
        : [...d.targets, target],
    }));

  const save = async () => {
    setBusy(true);
    setFormError(null);
    setFormNote(null);
    const body = { name: form.name, events: form.events };
    if (form.url.trim() || !form.id) body.url = form.url.trim();
    if (form.secret.trim()) body.secret = form.secret.trim();
    else if (form.dropSecret) body.secret = '';
    if (form.kind === 'webhook') body.template = form.template;
    try {
      const saved = form.id
        ? await api(`/settings/webhooks/${form.id}`, { method: 'PATCH', body })
        : await api('/settings/webhooks', { method: 'POST', body: { ...body, kind: form.kind } });
      put(saved);
      setForm(null);
      toast.done(t('Saved.'));
    } catch (err) {
      setFormError(err.message);
    } finally {
      setBusy(false);
    }
  };

  // The edit window's Test: what's typed, before Save (nothing is kept).
  const testTyped = async () => {
    setBusy(true);
    setFormError(null);
    setFormNote(null);
    const body = { name: form.name };
    if (form.id) body.id = form.id;
    else body.kind = form.kind;
    if (form.url.trim() || !form.id) body.url = form.url.trim();
    if (form.secret.trim()) body.secret = form.secret.trim();
    else if (form.dropSecret) body.secret = '';
    if (form.kind === 'webhook') body.template = form.template;
    try {
      const r = await api('/settings/webhooks/test', { method: 'POST', body });
      if (r.ok) setFormNote(r.detail);
      else setFormError(r.detail);
    } catch (err) {
      setFormError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const change = async (target, body) => {
    setBusy(true);
    setError(null);
    try {
      put(await api(`/settings/webhooks/${target.id}`, { method: 'PATCH', body }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const test = async (target) => {
    setBusy(true);
    setNotes((n) => ({ ...n, [target.id]: null }));
    try {
      const r = await api(`/settings/webhooks/${target.id}/test`, { method: 'POST' });
      put(r.target);
      setNotes((n) => ({ ...n, [target.id]: r }));
    } catch (err) {
      setNotes((n) => ({ ...n, [target.id]: { ok: false, detail: err.message } }));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (target) => {
    const sure = await ask({
      title: t('Remove {name}?', { name: target.name }),
      body: t("It stops getting Requestarr's alerts."),
      confirm: t('Remove'),
    });
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await api(`/settings/webhooks/${target.id}`, { method: 'DELETE' });
      setData((d) => ({ ...d, targets: d.targets.filter((x) => x.id !== target.id) }));
      if (form?.id === target.id) setForm(null);
    } catch (err) {
      setError(err.message);
      setFormError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const edit = (target) => {
    setFormError(null);
    setFormNote(null);
    setForm({
      id: target.id,
      kind: target.kind,
      name: target.name,
      url: '',
      secret: '',
      secretSet: target.secret_set,
      dropSecret: false,
      urlHint: target.url_hint,
      template: target.template || data.default_template,
      events: target.events,
    });
  };

  const labels = Object.fromEntries((data?.events || []).map((e) => [e.event, e.label]));

  return (
    <div className="max-w-4xl space-y-6">
      <section className="card space-y-3" aria-labelledby="webhooks-head">
        <div>
          <h2 id="webhooks-head" className="text-lg font-medium">{t('Chat apps, push services and webhooks')}</h2>
          <p className="mt-1 text-sm text-zinc-400">
            {t("Send alerts to Discord, Telegram, Slack (or Mattermost), ntfy, Pushover, Gotify, Pushbullet or any address that takes JSON, as well as to people's inboxes. Each one picks its alerts and gets each alert once, however many people hear about it. Links in alerts need the website address on Settings, Email.")}
          </p>
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {data && data.targets.length === 0 && <p className="text-sm text-zinc-400">{t('None yet.')}</p>}
        {data && data.targets.length > 0 && (
          <ul aria-label={t('Webhooks')} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
            {data.targets.map((target) => (
              <li key={target.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2">
                <div className="mr-auto min-w-0 space-y-0.5">
                  <p>
                    {target.name}{' '}
                    <span className="text-xs text-zinc-400">
                      · {t(KIND_WORD[target.kind])} · {target.url_hint}{!target.enabled && ` · ${t('turned off')}`}
                    </span>
                  </p>
                  <p className="text-xs text-zinc-400">
                    {target.events.length === (data.events || []).length
                      ? t('Every alert')
                      : target.events.map((e) => labels[e] || e).join('; ')}
                  </p>
                  <p className="text-xs text-zinc-400">
                    {!target.last_sent_at && t('Nothing sent yet')}
                    {target.last_sent_at && t('Last sent {when} {result}', {
                      when: when(target.last_sent_at),
                      result: target.last_ok
                        ? <span className="text-emerald-400">{t('worked')}</span>
                        : <span className="text-red-400">{t('failed: {error}', { error: target.last_error })}</span>,
                    })}
                  </p>
                  {notes[target.id] && (
                    <p role="status" className={`text-xs ${notes[target.id].ok ? 'text-emerald-400' : 'text-red-400'}`}>
                      {notes[target.id].detail}
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap gap-1">
                  <button type="button" className="btn-quiet" disabled={busy} onClick={() => test(target)}
                    aria-label={t('Send {name} a test', { name: target.name })}>{t('Test')}</button>
                  <button type="button" className="btn-quiet" disabled={busy} onClick={() => edit(target)}
                    aria-label={t('Edit {name}', { name: target.name })}>{t('Edit')}</button>
                  <button type="button" className="btn-quiet" disabled={busy}
                    onClick={() => change(target, { enabled: !target.enabled })}
                    aria-label={target.enabled ? t('Turn off {name}', { name: target.name }) : t('Turn on {name}', { name: target.name })}>
                    {target.enabled ? t('Turn off') : t('Turn on')}
                  </button>
                  <button type="button" className="btn-quiet" disabled={busy} onClick={() => remove(target)}
                    aria-label={t('Remove {name}', { name: target.name })}>{t('Remove')}</button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {data && (
          <button type="button" className="btn self-start" disabled={!!form}
            onClick={() => { setFormError(null); setFormNote(null); setForm(blank(data)); }}>
            {t('Add one')}
          </button>
        )}
      </section>
      {data && form && (
        <TargetDialog form={form} setForm={setForm} data={data} busy={busy} error={formError} notice={formNote}
          onSave={save} onTest={testTyped} onRemove={() => remove(data.targets.find((x) => x.id === form.id) || form)} onCancel={() => setForm(null)}
          onForgetSecret={() => setForm((f) => ({ ...f, dropSecret: !f.dropSecret }))} />
      )}
      {data?.personal && (
        <PersonalSection personal={data.personal} onSaved={(personal) => setData((d) => ({ ...d, personal }))} />
      )}
    </div>
  );
}

// People's own alert apps (My account): whether they can add them, and the
// server's Telegram bot, Pushover token and ntfy server those use. Admins
// never see anyone's own channels or tokens.
function PersonalSection({ personal, onSaved }) {
  const [on, setOn] = useState(personal.on);
  const [telegram, setTelegram] = useState('');
  const [pushover, setPushover] = useState('');
  const [ntfy, setNtfy] = useState(personal.ntfy_server);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const send = async (body) => {
    setError(null);
    const next = await api('/settings/webhooks/personal', { method: 'PUT', body });
    onSaved(next);
    setOn(next.on);
    setNtfy(next.ntfy_server);
    setTelegram('');
    setPushover('');
  };

  const { formProps } = useSettingsForm('personal', {
    dirty: on !== personal.on || !!telegram.trim() || !!pushover.trim() || ntfy.trim() !== personal.ntfy_server,
    save: async () => {
      const body = { on, ntfy_server: ntfy.trim() };
      if (telegram.trim()) body.telegram_token = telegram.trim();
      if (pushover.trim()) body.pushover_token = pushover.trim();
      try {
        await send(body);
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setOn(personal.on);
      setTelegram('');
      setPushover('');
      setNtfy(personal.ntfy_server);
      setError(null);
    },
  });

  // Removing a saved token happens at once, like any Remove. It sends only
  // that token: the page's other unsaved changes stay to be saved.
  const forget = async (body) => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await api('/settings/webhooks/personal', { method: 'PUT', body }));
      if ('telegram_token' in body) setTelegram('');
      if ('pushover_token' in body) setPushover('');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card space-y-3" aria-labelledby="personal-head">
      <div>
        <h2 id="personal-head" className="text-lg font-medium">{t("People's own alert apps")}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t("Let each person get their own alerts in Telegram, Pushover, Pushbullet or ntfy, or be mentioned in your Discord channel, from My account. They pick their own alerts; you don't see their details.")}
        </p>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} />
        {t('People can add their own alert apps')}
      </label>
      {on && (
        <form {...formProps} aria-label={t("People's own alert apps")} className="space-y-3">
          <label className="block text-sm">
            {t('Telegram bot token')}{' '}
            <span className="text-xs text-zinc-400">
              {personal.telegram_set ? t('(saved: {name})', { name: personal.telegram_name }) : t('(none yet: Telegram is off for people)')}
            </span>
            <input className="field mt-1 font-mono text-xs" type="password" autoComplete="off" maxLength={200}
              placeholder={personal.telegram_set ? t('Type a new one to change it') : t('From @BotFather')}
              value={telegram} onChange={(e) => setTelegram(e.target.value)} />
            <span className="mt-1 block text-xs text-zinc-400">
              {t('People start a chat with your bot and type their Telegram ID.')}
            </span>
          </label>
          <label className="block text-sm">
            {t('Pushover application token')}{' '}
            <span className="text-xs text-zinc-400">
              {personal.pushover_set ? t('(saved)') : t('(optional: without one, people bring their own)')}
            </span>
            <input className="field mt-1 font-mono text-xs" type="password" autoComplete="off" maxLength={100}
              placeholder={personal.pushover_set ? t('Type a new one to change it') : ''}
              value={pushover} onChange={(e) => setPushover(e.target.value)} />
          </label>
          <label className="block text-sm">
            {t("ntfy server for people's topics")}
            <input className="field mt-1 font-mono text-xs" type="url" maxLength={200}
              value={ntfy} onChange={(e) => setNtfy(e.target.value)} />
          </label>
          {!personal.discord_ready && (
            <p className="text-xs text-zinc-400">{t('Discord mentions need a Discord channel above.')}</p>
          )}
          {(personal.telegram_set || personal.pushover_set) && (
            <div className="flex flex-wrap gap-2">
              {personal.telegram_set && (
                <button type="button" className="btn-quiet" disabled={busy}
                  onClick={() => forget({ telegram_token: '' })}>{t('Remove the bot')}</button>
              )}
              {personal.pushover_set && (
                <button type="button" className="btn-quiet" disabled={busy}
                  onClick={() => forget({ pushover_token: '' })}>{t('Remove the Pushover token')}</button>
              )}
            </div>
          )}
        </form>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </section>
  );
}

function TargetDialog({ form, setForm, data, busy, error, notice, onSave, onTest, onRemove, onCancel, onForgetSecret }) {
  const set = (field) => (e) => setForm({ ...form, [field]: e.target.value });
  const address = ADDRESS[form.kind];
  const secret = SECRET[form.kind];
  const tick = (event) => (e) =>
    setForm({
      ...form,
      events: e.target.checked ? [...form.events, event] : form.events.filter((x) => x !== event),
    });
  // Test needs an address (or a saved one) and a token where one's needed.
  const reachable =
    (form.id || form.url.trim() || address.optional) &&
    (form.id || !secret?.needed || form.secret.trim());
  const ok = form.name.trim() && form.events.length > 0 && reachable;
  return (
    <EditDialog title={form.id ? t('Edit {name}', { name: form.name }) : t('Add a webhook')}
      onClose={onCancel} onSave={onSave} onTest={onTest} onDelete={form.id ? onRemove : null}
      busy={busy} changed={!!form.dropSecret} canSave={!!ok} canTest={!!reachable} error={error} notice={notice}>
      <FieldGroup title={t('Connection')}>
        {!form.id && (
          <label className="block text-sm">
            {t('Where to send')}
            <select className="field mt-1" value={form.kind} data-autofocus
              onChange={(e) => setForm({ ...form, kind: e.target.value, url: '', secret: '' })}>
              {KINDS.map(([k, word]) => <option key={k} value={k}>{t(word)}</option>)}
            </select>
          </label>
        )}
        <label className="block text-sm">
          {t('Name')}
          <input className="field mt-1" maxLength={64} placeholder={t('Family Discord')} value={form.name}
            data-autofocus={form.id ? true : undefined} onChange={set('name')} />
        </label>
        <div>
          <label className="block text-sm">
            {t(address.label)}
            <input className="field mt-1 font-mono text-xs" type={WEB.has(form.kind) ? 'url' : 'text'} maxLength={1000}
              aria-describedby="target-address-help" autoComplete="off"
              placeholder={form.id ? t('Saved (hidden): {hint}. Type a new one to change it.', { hint: form.urlHint }) : t(address.placeholder)}
              value={form.url} onChange={set('url')} />
          </label>
          <p id="target-address-help" className="mt-1 text-xs text-zinc-400">{t(address.help)}</p>
        </div>
        {secret && (
          <div className="space-y-1">
            <label className="block text-sm">
              {t(secret.label)}
              <input className="field mt-1 font-mono text-xs" type="password" autoComplete="off" maxLength={500}
                placeholder={form.secretSet && !form.dropSecret ? t('Saved (hidden). Type a new one to change it.') : t(secret.placeholder)}
                value={form.secret} onChange={set('secret')} />
            </label>
            {secret.help && <p className="text-xs text-zinc-400">{t(secret.help)}</p>}
            {/* Kept only on Save, like the rest of the window. */}
            {form.id && form.secretSet && !secret.needed && (
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className="btn-quiet" disabled={busy} onClick={onForgetSecret}>
                  {form.dropSecret ? t('Keep the saved one') : t('Remove the saved one')}
                </button>
                {form.dropSecret && <p className="text-xs text-amber-300">{t('It goes when you press Save.')}</p>}
              </div>
            )}
          </div>
        )}
      </FieldGroup>
      <FieldGroup title={t('Send these alerts')}>
        {data.events.map((e) => (
          <label key={e.event} className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.events.includes(e.event)} onChange={tick(e.event)} />
            {e.label}
          </label>
        ))}
      </FieldGroup>
      {form.kind === 'webhook' && (
        <FieldGroup title={t('JSON to send')}>
          <label className="block text-sm">
            <span className="sr-only">{t('JSON to send')}</span>
            <textarea className="field mt-1 font-mono text-xs" rows={12} spellCheck={false} maxLength={20000}
              value={form.template} onChange={set('template')} />
          </label>
          <button type="button" className="btn-quiet" onClick={() => setForm({ ...form, template: data.default_template })}>
            {t('Start again from the example')}
          </button>
          <details className="text-xs text-zinc-400">
            <summary className="cursor-pointer text-sm text-zinc-300">{t('Placeholders')}</summary>
            <p className="mt-1">{t("Put each one inside quotes. It's filled in as text, or left empty.")}</p>
            <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
              {data.placeholders.map((p) => (
                <div key={p.name} className="contents">
                  <dt className="font-mono text-zinc-300">{`{{${p.name}}}`}</dt>
                  <dd>{p.about}</dd>
                </div>
              ))}
            </dl>
          </details>
        </FieldGroup>
      )}
    </EditDialog>
  );
}
