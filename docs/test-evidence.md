# Verified local test evidence — 15 December 2026

## Pytest
Command: `docker compose exec -T api python -m pytest -q -s`.
Observed terminal summary: `10 passed, 1 warning in 6.88s`. The warning is a Starlette/AnyIO BlockingPortal deprecation warning. The supplied Compose configuration sets TEST_DATABASE_URL to the isolated railslot_test MySQL database and the suite isolates Redis test keys. The seven original smoke tests and three live tests passed. The following outcomes are inferred from the passing test assertions, not separately transcribed from the console:
- Five simultaneous hold requests: one 201 and four 409.
- Four simultaneous confirmation requests: all 200, one booking ID and one row.
- Redis: five admitted, two wait in FIFO order; sixth promoted before seventh; attempt 13 returns 429.

## Postman
14 requests, 21 passed assertions, zero failures, zero errors, one iteration, 4.192 s total and 57 ms average response time. Competing hold returned 409 as intended. This is a functional run, not a load test.

## Browser and demo
Arjun booked Coromandel Link A03, reference 7974B9D5, fictional fare INR 480; booking history displayed the confirmed ticket. A separate script demo on A01 confirmed Arjun, rejected Vikram (409), returned the same ID on replay, cancelled the booking and returned the seat to AVAILABLE.

## Startup troubleshooting
Initial API startup encountered MySQL connection refused. Restart after DB readiness recovered the API. The local Compose health checks were changed to IPv4 loopback and TCP MySQL ping; four containers subsequently reported healthy. The demo script originally passed multiple trip IDs; selecting one ID fixed it. Preserve the working local compose.yaml and demo.ps1 files.

## Scope
Local fictional portfolio demo only. No actual payments, tickets, public deployment or production load testing. GitHub Actions pending; add evidence after upload. Screenshot crops remove unrelated split-screen content. Original evidence is supplied by the user.
