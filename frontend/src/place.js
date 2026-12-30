// Names for TMDB's language codes (es-ES) and countries (DE), in the
// browser's own language, and the pickers' lists sorted by those names.
function displayNames(type) {
  const locale = (typeof navigator !== 'undefined' && navigator.language) || 'en';
  try {
    return new Intl.DisplayNames([locale, 'en'], { type });
  } catch {
    return null;
  }
}

export function languageName(code) {
  try {
    return displayNames('language')?.of(code) || code;
  } catch {
    return code;
  }
}

export function regionName(code) {
  try {
    return displayNames('region')?.of(code) || code;
  } catch {
    return code;
  }
}

export function byName(codes, name) {
  return [...codes].sort((a, b) => name(a).localeCompare(name(b)));
}
