// The website's words in other languages.
//
// English is written in the code and is its own key:
//   t('Save')                                  → the word, translated
//   t('Remove {name}?', { name: c.name })      → with a value filled in
//   t('Read the {page}.', { page: <Link …/> }) → a value can be an element
//   tp(count, '{n} phone', '{n} phones')       → by number, with {n}
//   N('Stream')                                → marks words kept in a list
//                                                 outside a component; call
//                                                 t() where they're shown
//   labels({ movie: N('Movie') })              → an object whose words come
//                                                 out translated when read
// Each other language is a file in locales/ (es.json, pt-BR.json): one
// object from English to its words, and for tp() an object by plural form
// ({ one, other, few, … }) under the key 'one|other'. A file is loaded only
// when its language is picked; words it doesn't have stay English.
// scripts/i18n-check.mjs lists the words each file is missing.
import { Fragment, cloneElement, createElement, isValidElement, useSyncExternalStore } from 'react';

const FILES = import.meta.glob('./locales/*.json', { import: 'default' });
const SAVED = 'requestarr-language';

let words = {};
let language = 'en';
let plural = new Intl.PluralRules('en');
const listeners = new Set();

// The languages the website's own words come in (besides English).
export const TRANSLATED = Object.keys(FILES).map((path) => path.slice('./locales/'.length, -'.json'.length));

// The file for a TMDB-style language (es-MX): its own, else its language's.
export function fileFor(code) {
  if (!code) return null;
  return [code, code.split('-')[0]].find((c) => TRANSLATED.includes(c)) || null;
}

export function currentLanguage() {
  return language;
}

export async function setLanguage(code) {
  const file = fileFor(code);
  let next = {};
  if (file) {
    try {
      next = (await FILES[`./locales/${file}.json`]()) || {};
    } catch {
      next = {};
    }
  }
  words = next;
  language = file && Object.keys(next).length ? file : 'en';
  plural = new Intl.PluralRules(language);
  if (typeof document !== 'undefined') document.documentElement.lang = language;
  try {
    if (code) localStorage.setItem(SAVED, code);
  } catch {
    // private browsing: the next visit starts from the browser's language
  }
  listeners.forEach((f) => f());
  return language;
}

// Before anyone is signed in: the last language used here, else the
// browser's.
export function startingLanguage() {
  try {
    const saved = localStorage.getItem(SAVED);
    if (saved) return saved;
  } catch {
    // ignore
  }
  return (typeof navigator !== 'undefined' && navigator.language) || 'en';
}

function fill(text, vars) {
  if (!vars) return text;
  const parts = text.split(/\{(\w+)\}/);
  if (parts.length === 1) return text;
  let rich = false;
  const out = parts.map((part, i) => {
    if (i % 2 === 0) return part;
    const value = vars[part];
    if (value === undefined || value === null) return `{${part}}`;
    if (isValidElement(value)) {
      rich = true;
      return cloneElement(value, { key: i });
    }
    return String(value);
  });
  return rich ? createElement(Fragment, null, ...out) : out.join('');
}

export function t(text, vars) {
  const theirs = words[text];
  return fill(typeof theirs === 'string' && theirs ? theirs : text, vars);
}

export function tp(count, one, other, vars) {
  const theirs = words[`${one}|${other}`];
  let text = count === 1 ? one : other;
  if (theirs && typeof theirs === 'object') {
    text = theirs[plural.select(count)] || theirs.other || text;
  }
  return fill(text, { n: count.toLocaleString(language), ...vars });
}

// A label ("Movies") used as a word inside a sentence: lowercase, except in
// languages that write nouns with a capital (German).
const CAPITAL_NOUNS = new Set(['de', 'lb']);

export function midSentence(word) {
  if (word === undefined || word === null) return word;
  return CAPITAL_NOUNS.has(language.split('-')[0]) ? String(word) : String(word).toLowerCase();
}

// A time of day the way this language writes it: "3:05 PM" in English,
// "15:05" in German.
export function timeOfDay(date) {
  if (language === 'en') {
    const hour = date.getHours();
    const minute = String(date.getMinutes()).padStart(2, '0');
    return `${hour % 12 || 12}:${minute} ${hour < 12 ? 'AM' : 'PM'}`;
  }
  return date.toLocaleTimeString(language, { hour: 'numeric', minute: '2-digit' });
}

// A date's locale for toLocaleDateString: US English for English ("Dec 29,
// 2026", to go with "1:04 PM", whatever the browser's own locale), else the
// language in use.
export function dateLocale() {
  return language === 'en' ? 'en-US' : language;
}

export function N(text) {
  return text;
}

// For objects of words kept outside components (KIND_LABEL[kind]): each
// word is translated when it's read, so the places that read them stay
// as they are.
export function labels(words) {
  return new Proxy(words, {
    get(target, key, receiver) {
      const value = Reflect.get(target, key, receiver);
      return typeof value === 'string' ? t(value) : value;
    },
  });
}

function subscribe(f) {
  listeners.add(f);
  return () => listeners.delete(f);
}

// The language in use; a component that calls it draws again when it
// changes.
export function useLanguage() {
  return useSyncExternalStore(subscribe, currentLanguage, currentLanguage);
}
