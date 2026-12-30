# Translating Requestarr

Requestarr comes in English, Spanish, French, German and Portuguese (Brazil). The four
translations were made by machine, so some wording will be off. Fixes and new languages
are very welcome, and you don't need to be a programmer to help.

## How it works

- English is written in the code, and each English sentence is its own key.
- Each language is one plain JSON file: the English on the left, your words on the right.
- A word or sentence a file doesn't have shows in English, so a half-done file is fine.
- Values in braces, like `{name}` or `{n}`, are filled in by Requestarr. Keep them as they
  are; you can move them around the sentence.

```json
{
  "Approve": "Aprobar",
  "Remove {name}?": "¿Quitar a {name}?"
}
```

## The files

| What | Where | Languages are named |
| --- | --- | --- |
| The website | `frontend/src/locales/` | `es.json`, `pt-BR.json` |
| Alerts, emails and the server's messages | `backend/requestarr/locales/` | the same |
| The phone and Apple TV apps | `mobile/src/lib/locales/` | the same |
| The iPhone's own prompts (your photos, your home network) | `mobile/native-locales/` | the same, plus `en.json` |

Name a new file after the language, with its country only when it differs by country:
`it.json`, `nl.json`, `pt-PT.json`, `zh-TW.json`. Someone who picks Mexican Spanish
(`es-MX`) gets `es-MX.json` if there is one, and `es.json` if not.

## Words that change with a number

Some keys hold two English forms joined by `|`, one for 1 and one for every other number.
Give your language's forms by name: `one`, `two`, `few`, `many` and `other`, as your
language uses them ([the list for each language](https://www.unicode.org/cldr/charts/latest/supplemental/language_plural_rules.html)).
`other` is always needed.

```json
{
  "{n} request|{n} requests": { "one": "{n} solicitud", "other": "{n} solicitudes" }
}
```

## Fix a word

1. Find the English in the right file (search for it).
2. Change the words on the right.
3. Send a pull request, or open an issue with the old and new wording.

## Add a language

1. Make the empty files. From the top folder:

   ```sh
   cd frontend && node scripts/i18n-check.mjs --write it
   cd ../backend && python scripts/i18n_check.py --write it
   cd ../mobile && node scripts/i18n-check.mjs --write it
   ```

   Each file gets every key, with empty values. Empty values stay English.

2. For the iPhone's own prompts, copy `mobile/native-locales/en.json` to your language's
   name, translate it, and add the file to `locales` in `mobile/app.json`. Keep `en.json`
   English: it tells the iPhone that English is one of the app's languages.

3. Fill in what you can, and send a pull request. Add the language to `TRANSLATED` in
   `frontend/src/i18n.js` and `mobile/src/lib/i18n.js` so it's offered, or say so in the pull
   request and a maintainer will.

## Keep files up to date

When the English changes, run the same commands without `--write` to see what each file is
missing and what it has that the code no longer uses. With `--write` the file keeps every
translation that still matches, drops the old ones and adds the new keys empty.

The tests check every file: each key must be in the code, and a translation may only use the
`{values}` its English has.

## For developers

- Website: `t('Save')`, `t('Remove {name}?', { name })`, `tp(count, '{n} phone', '{n} phones')`
  from `src/i18n.js`. Words kept outside a component are marked `N('…')`, or kept in
  `labels({ … })`, and shown with `t()`.
- Server: `tr("…")` for what goes straight back in a reply (it follows the request's
  `Accept-Language`), `say("…")` for alerts, which are put into each person's language when
  they're sent. Both are in `requestarr/services/words.py`.
- Phone and Apple TV: `t()` and `tp()` from `src/lib/i18n.js`, as on the website.
- Write one key per whole sentence, with `{values}` for anything that changes. Never glue
  translated pieces together. Keys must be plain strings in quotes, so the check scripts find
  them.
