// Lighthouse on the sign-in page and the main pages of the throwaway copy
// (.github/workflows/quality.yml), at phone size (Lighthouse's own slow-phone
// settings) and on a desktop. Signed-in pages get the account's sign-in
// cookie as a request header. Every page must score 100 for accessibility
// and best practices and 90 or more for speed. Adapted from The Vault's.
//
//   LIGHTHOUSE=<path to lighthouse's cli> node .github/scripts/lighthouse.mjs
//   (needs REQUESTARR_URL, REQUESTARR_ADMIN_COOKIE, REQUESTARR_MEMBER_COOKIE)
//
// The scores go in the job's summary; what pulled a score down is printed.
//
// Speed on the slow-phone settings moves from run to run (the copy's own
// start-up work shares the runner's processors), so each phone page runs
// three times and the run with the middle speed score counts, as
// Lighthouse's own guide advises. Desktop runs once.
//
// A run that crashes (Lighthouse exits with an error, or its report has a
// runtimeError such as NO_NAVSTART) is tried again, at most twice, and the
// log says so. A crashed run never counts as a score. A page fails only when
// all three tries crash, and the table is written for every page that worked.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const base = process.env.REQUESTARR_URL.replace(/\/$/, '');
const member = process.env.REQUESTARR_MEMBER_COOKIE;
const admin = process.env.REQUESTARR_ADMIN_COOKIE;
const lighthouse = process.env.LIGHTHOUSE;
const PAGES = [
  ['Sign-in page', '/', null],
  ['Discover', '/', member],
  ['Requests', '/requests', member],
  ['My account', '/account', member],
  ['Settings > Connections (admin)', '/settings/connections', admin],
  ['System > Status (admin)', '/system/status', admin],
];
const NEED = { accessibility: 1, 'best-practices': 1, performance: 0.9 };
const tmp = process.env.RUNNER_TEMP || fs.mkdtempSync('lighthouse-');
const out = path.join(tmp, 'lighthouse', path.sep);
fs.mkdirSync(out, { recursive: true });
// The cookie header goes outside the folder that's uploaded, and each report
// loses it even when Lighthouse stops on a page.
const headers = path.join(tmp, 'lighthouse-headers.json');
function strip(file) {
  if (!fs.existsSync(file)) return null;
  let report;
  try {
    report = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    // Half written: it can't be read, and may still hold the cookie.
    fs.rmSync(file, { force: true });
    return null;
  }
  delete report.configSettings?.extraHeaders;
  fs.writeFileSync(file, JSON.stringify(report));
  return report;
}

function run(preset, where, cookie, file) {
  const args = [
    lighthouse,
    `${base}${where}`,
    '--output=json',
    `--output-path=${file}`,
    '--quiet',
    '--no-enable-error-reporting',
    '--only-categories=performance,accessibility,best-practices',
    '--chrome-flags=--headless=new --no-sandbox',
  ];
  if (preset === 'desktop') args.push('--preset=desktop');
  if (cookie) {
    fs.writeFileSync(headers, JSON.stringify({ Cookie: `requestarr_session=${cookie}` }));
    args.push(`--extra-headers=${headers}`);
  }
  let crash = null;
  try {
    execFileSync(process.execPath, args, { stdio: 'inherit' });
  } catch (err) {
    crash = `Lighthouse exited with ${err.status ?? err.message}`;
  } finally {
    fs.rmSync(headers, { force: true });
  }
  // Stripped even after a crash, so no report keeps the cookie.
  const report = strip(file);
  if (!crash && !report) crash = 'no report was written';
  if (!crash && report.runtimeError) crash = `${report.runtimeError.code}: ${report.runtimeError.message}`;
  if (crash) {
    fs.rmSync(file, { force: true });
    return { crash };
  }
  return { report };
}

// One run, tried again at most twice if it crashes. Null if every try did.
const TRIES = 3;
function measure(preset, name, where, cookie, file) {
  let last = null;
  for (let attempt = 1; attempt <= TRIES; attempt += 1) {
    const { report, crash } = run(preset, where, cookie, file);
    if (report) return { report };
    last = crash;
    const next = attempt < TRIES ? ', running it again' : '; giving up on this run';
    console.log(`::warning::${preset}, ${name}: try ${attempt} of ${TRIES} crashed (${crash})${next}.`);
  }
  return { crash: last };
}

const RUNS = { phone: 3, desktop: 1 };
const rows = [];
const problems = [];
for (const preset of ['phone', 'desktop']) {
  for (const [name, where, cookie] of PAGES) {
    const file = `${out}${preset}-${rows.length}.json`;
    const runs = [];
    let crash = null;
    for (let i = 1; i <= RUNS[preset]; i += 1) {
      const each = RUNS[preset] === 1 ? file : `${out}${preset}-${rows.length}-run${i}.json`;
      const result = measure(preset, name, where, cookie, each);
      if (result.report) runs.push({ each, report: result.report });
      else crash = result.crash;
    }
    if (runs.length === 0) {
      rows.push([preset, name, 'crashed', 'crashed', 'crashed']);
      problems.push(`${preset}, ${name}: Lighthouse crashed on every try (${crash}).`);
      continue;
    }
    // The middle run by speed among the ones that worked; its report is kept.
    runs.sort((a, b) => (a.report.categories.performance?.score ?? 0) - (b.report.categories.performance?.score ?? 0));
    const { each: kept, report } = runs[Math.floor(runs.length / 2)];
    if (kept !== file) {
      fs.renameSync(kept, file);
      for (const r of runs) if (r.each !== kept) fs.rmSync(r.each, { force: true });
    }
    const score = (id) => report.categories[id]?.score ?? 0;
    rows.push([preset, name, ...Object.keys(NEED).map((id) => Math.round(score(id) * 100))]);
    for (const [id, need] of Object.entries(NEED)) {
      if (score(id) >= need) continue;
      const lost = report.categories[id].auditRefs
        .filter((ref) => ref.weight > 0 && (report.audits[ref.id]?.score ?? 1) < 1)
        .map((ref) => `${ref.id} (${report.audits[ref.id].displayValue || report.audits[ref.id].score})`);
      problems.push(`${preset}, ${name}: ${id} ${Math.round(score(id) * 100)}, needs ${need * 100}. Lost on: ${lost.join(', ')}`);
    }
  }
}

const table = [
  '| Size | Page | Accessibility | Best practices | Speed |',
  '| --- | --- | --- | --- | --- |',
  ...rows.map((r) => `| ${r.join(' | ')} |`),
].join('\n');
console.log(table);
console.log(`Reports: ${out}`);
if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, `## Lighthouse\n\n${table}\n`);
for (const p of problems) console.log(`::error::${p}`);
process.exit(problems.length ? 1 : 0);
