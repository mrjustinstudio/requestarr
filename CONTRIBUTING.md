# Contributing to Requestarr

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Before you start

- **Bugs and ideas:** open an issue with the form, so the details are there.
- **Bigger changes:** open an issue first, so nobody builds something that won't fit.
- **Security problems:** report them privately (the Security tab's **Report a vulnerability**, or email), not in an issue; see [SECURITY.md](SECURITY.md).
- **Translations:** fix wording or add a language with plain JSON files; see
  [TRANSLATING.md](TRANSLATING.md).

## Run it from source

You need Python 3.11 or newer and Node 22.13 or newer.

1. The server:

   ```sh
   cd backend
   python -m venv .venv
   . .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -e '.[dev]'
   requestarr                  # http://localhost:7979, data in ./data
   ```

2. The website, in a second terminal (it sends `/api` to the server):

   ```sh
   cd frontend
   npm install
   npm run dev                 # http://localhost:5173
   ```

3. The Docker image: `docker build -t requestarr .` from the top folder.

## Checks

Run these before a pull request; GitHub runs the same ones on every pull request.

```sh
cd backend
ruff check requestarr tests scripts
ruff format --check requestarr tests scripts
pytest

cd ../frontend
npm run lint
npm test
npm run build
```

Deeper checks (`.github/workflows/quality.yml`) run after a merge and each week: gitleaks,
Semgrep, Trivy, who each route answers, Schemathesis, OWASP ZAP, the browser journeys with axe
and the width check (`frontend/e2e/`), and Lighthouse. To run the journeys yourself, start a new
copy with an empty data folder (they make its first admin), then:

```sh
cd frontend
npm install --no-save @playwright/test@1.66.1 @axe-core/playwright@4.14.1
npx playwright install chromium
REQUESTARR_URL=http://127.0.0.1:7979 npx playwright test --config e2e/playwright.config.js
```

The width check (`e2e/widths.e2e.js`, the `widths` project) and the journeys both run after
`first-run`, which makes the admin account. The width check opens the sign-in page, and the main
pages as a member and as an admin, at 320, 390, 768 and 1440 px, in English and German, with the
menus open, Search showing made-up results of every kind and Discover made-up rows on every tab.
It fails if anything runs past the screen's edge or is cut off sideways by a box around it, words
run out of a button or line (or reach a button's border), or a cover is drawn out of its shape. Text ending in "…" and rows made to scroll sideways are fine. It
makes its own member for each test and removes it after, keeps no searches, and puts each
person's language back. Title pages and dialogs aren't opened. On a copy that already has people
(made-up titles, say), run it alone:

```sh
REQUESTARR_URL=http://127.0.0.1:7979 E2E_USER=<admin> E2E_PASS=<password> \
  npx playwright test --config e2e/playwright.config.js --project widths --no-deps
```

Add `E2E_WIDTH_SEARCH=<word>` to search the copy's own titles instead of the made-up results,
`E2E_WIDTH_PATHS=/title/movie/1,...` to add title pages, `E2E_LANGUAGES=en,de,es,fr,pt-BR` for
more languages, and `E2E_MEMBER`/`E2E_MEMBER_PASS` to use an existing member. Fonts differ between
systems (the workflow runs on Linux), so trust its run over one on your own computer.

- Changed a colour? Check it in both looks (My account, Appearance). The light look swaps the
  palette in `frontend/src/index.css`; words need 4.5:1 contrast against what's behind them.
- Changed the icon? Run `node scripts/make-icons.mjs` from `frontend/` and commit what it writes
  in `public/`.
- Changed an app-key route (`/api/service/...`)? Run `python scripts/export_openapi.py` from
  `backend/`; a test fails until `docs/openapi.json` matches.
- Add tests for what you change, and for any security change always.
- Changed the database (a table or column in `models.py`)? Add a numbered step to
  `backend/requestarr/migrations.py` as well. `tests/test_migrations.py` upgrades a database made
  by 0.9.0 and fails until a step makes it match a new one.
- Add a line to `CHANGELOG.md` under the next version.

## Style

- Words people read in the app are short and plain, in everyday English.
- Saved keys and passwords are never sent back by the API and never written to the logs.

## License

Requestarr is GPL-3.0-or-later. By sending a pull request you agree that your work is published
under the same license.
