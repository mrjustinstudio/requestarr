# Security

## Reporting a problem

Please don't report security problems in public issues. Email **hello@mrjustin.studio** with:

1. What the problem is, and what someone could do with it.
2. The steps to show it, and the Requestarr version (at the bottom of the Settings page).
3. How you'd like to be credited, if at all.

You'll get an answer within a week. Once a fix is out, the release notes say what was fixed and
thank you, unless you'd rather not be named.

## Supported versions

Only the newest release gets security fixes. Requestarr is in beta (0.x), so please stay on the
latest version.

## Good to know when you run it

- The first admin can only be made from the home network, or with the one-time setup code
  Requestarr writes to its log (or by anyone with `REQUESTARR_ALLOW_REMOTE_SETUP=true`). Wrong
  codes count like wrong passwords.
- Forwarded headers (`X-Forwarded-For` and the like) are believed only from
  `REQUESTARR_TRUSTED_PROXIES`. A request with them from any other address never counts as coming
  from home.
- Saved keys and passwords are never sent back by the API, and a saved key only goes to the
  address it was saved with.
- Set `REQUESTARR_TRUSTED_PROXIES` only to your reverse proxy's address (see the README).
- The Docker image runs as `PUID:PGID`, never as root.
