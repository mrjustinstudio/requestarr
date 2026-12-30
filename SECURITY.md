# Security

## Reporting a problem

Please report security problems privately, not in a public issue, either way:

- on GitHub: the repository's **Security** tab, then **Report a vulnerability**
  ([open the form](https://github.com/mrjustinstudio/requestarr/security/advisories/new));
- or by email to **hello@mrjustin.studio**.

Please include:

1. What the problem is, and what someone could do with it.
2. The steps to show it, and the Requestarr version (System > Status, under About, or the image tag
   you run).
3. How you'd like to be credited, if at all.

You'll get an answer within a week. Once a fix is out, the release notes say what was fixed and
thank you, unless you'd rather not be named.

## Published notices

- 0.9.1: [GHSA-fqw9-fpvj-m525](https://github.com/mrjustinstudio/requestarr/security/advisories/GHSA-fqw9-fpvj-m525)
  (requests of any size were read into memory). Fixed in 0.9.1; update to it or later.

All notices: [Security advisories](https://github.com/mrjustinstudio/requestarr/security/advisories).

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
