// Lists the words each translation file (src/locales/*.json) is missing or
// no longer needs. With --write LANG, adds LANG's missing words (empty, so
// they stay English until filled in) and drops ones the code doesn't use.
//   node scripts/i18n-check.mjs
//   node scripts/i18n-check.mjs --write es
import { readFileSync, readdirSync, statSync, writeFileSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { keysIn } from './i18n-keys.mjs';

const src = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');
const locales = join(src, 'locales');

function sources(folder) {
  return readdirSync(folder).flatMap((name) => {
    const path = join(folder, name);
    if (statSync(path).isDirectory()) return name === 'locales' ? [] : sources(path);
    return /\.(jsx?)$/.test(name) && !/\.test\./.test(name) && name !== 'i18n.js' ? [readFileSync(path, 'utf8')] : [];
  });
}

// Nothing translated yet: missing, empty, or a plural with no form filled in.
function blank(value) {
  if (value && typeof value === 'object') return !Object.values(value).some((v) => v);
  return !value;
}

// Translated: a text, or a plural with every form filled in.
function filled(value) {
  if (value && typeof value === 'object') return Object.values(value).length > 0 && Object.values(value).every((v) => typeof v === 'string' && v);
  return Boolean(value);
}

const used = [...new Set(sources(src).flatMap(keysIn))].sort();
const write = process.argv.indexOf('--write');
const only = write >= 0 ? process.argv[write + 1] : null;
const files = readdirSync(locales).filter((f) => f.endsWith('.json')).map((f) => f.slice(0, -5));
if (only && !files.includes(only)) files.push(only);
console.log(`${used.length} words in the code.`);
for (const lang of files.sort()) {
  const path = join(locales, `${lang}.json`);
  const words = existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : {};
  // A plural counts once every form is filled in.
  const missing = used.filter((k) => !filled(words[k]));
  const stale = Object.keys(words).filter((k) => !used.includes(k));
  console.log(`${lang}: ${missing.length} missing, ${stale.length} no longer used`);
  if (lang === only) {
    const out = {};
    // Empty, plurals too: the translator (D:/Code/translator) fills empty
    // values, and an empty one reads in English.
    // A plural with no form filled in becomes '' too.
    for (const k of used) out[k] = blank(words[k]) ? '' : words[k];
    writeFileSync(path, `${JSON.stringify(out, null, 2)}\n`);
    console.log(`Wrote ${path}`);
  }
}
