import { dateLocale, t } from './i18n.js';

// A file's size as the System pages show it: "512 bytes", "2.0 KB",
// "14 MB" (1 KB = 1,024 bytes), with the language's own decimal mark
// ("2,0 KB" in German).
export function fileSize(bytes) {
  if (bytes === null || bytes === undefined) return '—';
  if (bytes < 1024) return t('{bytes} bytes', { bytes: bytes.toLocaleString(dateLocale()) });
  const units = ['KB', 'MB', 'GB', 'TB'];
  let n = bytes / 1024;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  const digits = n < 10 ? 1 : 0;
  const shown = n.toLocaleString(dateLocale(), { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${shown} ${units[i]}`;
}
