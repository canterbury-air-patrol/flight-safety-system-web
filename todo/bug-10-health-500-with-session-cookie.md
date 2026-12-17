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
