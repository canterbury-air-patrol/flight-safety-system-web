# BUG-10: the health probe answers 500, not 503, to a caller with a session

Filed 2026-12-17 from CAP `tools/test/todo/34` (found writing Path I `i04`,
TC-WEB-017).

**Status: Resolved 2026-12-17** on branch `fix/health-endpoint-session-db`.

## Summary

With PostgreSQL stopped, `GET /health/` answered `503 unavailable` to an
anonymous caller and `500` to one carrying a `sessionid` cookie. The view
caught the database failure correctly. The 500 came afterwards: with
`SESSION_SAVE_EVERY_REQUEST = True`, `SessionMiddleware` saves the session
after every response, and that save hit the missing database. The same
setting meant a monitor polling with an operator's cookie kept that
operator's session alive.

## Resolution

`main.middleware.HealthCheckMiddleware`, placed after `SecurityMiddleware`
and before `SessionMiddleware`, answers the probe itself. Nothing about the
probe needs a session, a user or a CSRF check. Two regression tests: the 503
with a logged-in client while session load/save fail, and no session cookie
set on a health response.

## Review follow-up (PR #876, Sourcery)

The middleware matched `request.path_info` against `reverse('health')`, so
two requests still reached `SessionMiddleware`:

- **Mounted under a script prefix.** `reverse()` includes the prefix and
  `path_info` does not, so nothing matched (and the first request's prefix
  was cached for all later ones).
- **`/health` without the slash.** `CommonMiddleware`, which sits after
  `SessionMiddleware`, redirects it to `/health/`, so the session was saved
  first: a 500 with the database down, and a refreshed session otherwise.

The middleware now resolves `path_info` the way the URL dispatcher does,
and answers the slashless form with the same permanent redirect
`CommonMiddleware` would give (when `APPEND_SLASH` is on), before any
session is touched.
