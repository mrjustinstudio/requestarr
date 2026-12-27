# Contributing to Requestarr

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Before you start

- **Bugs and ideas:** open an issue with the form, so the details are there.
- **Bigger changes:** open an issue first, so nobody builds something that won't fit.
- **Security problems:** email instead; see [SECURITY.md](SECURITY.md).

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

- Changed an app-key route (`/api/service/...`)? Run `python scripts/export_openapi.py` from
  `backend/`; a test fails until `docs/openapi.json` matches.
- Add tests for what you change, and for any security change always.
- Add a line to `CHANGELOG.md` under the next version.

## Style

- Words people read in the app are short and plain, in everyday English.
- Saved keys and passwords are never sent back by the API and never written to the logs.

## License

Requestarr is GPL-3.0-or-later. By sending a pull request you agree that your work is published
under the same license.
