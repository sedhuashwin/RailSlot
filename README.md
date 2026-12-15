# RailSlot — Concurrent Railway Ticket Booking & Reservation System

Full-stack software engineering portfolio demo using fictional train schedules, not affiliated with a railway operator. No real tickets, payments, or personal data are required.

**Stack:** Python · FastAPI · SQLAlchemy · MySQL 8.4 · Redis · React · Docker Compose · Pytest · Postman · GitHub Actions.

## Start on Windows

1. Extract the ZIP. Open the inner `RailSlot` folder in VS Code. Start Docker Desktop.
2. In Terminal > New Terminal, run `powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1`.
3. Wait for all four services to be healthy (`docker compose ps`). Open **http://localhost:5174** and **http://localhost:8003/docs**. The ports are separate from UrbanNest.
4. Register using a fictional email, such as `arjun@example.test`, and a demo password of 8+ characters. Search Chennai to Bengaluru, select a train, join the queue, choose a green seat, confirm within 120 seconds, and view/cancel in My tickets.
5. Run the automated demo from the terminal: `powershell -NoProfile -ExecutionPolicy Bypass -File .\demo.ps1`. It uses random demo emails. If a queue is busy, let its 90-second admission leases expire, then try again.
6. Run full integration tests: `docker compose exec -T api python -m pytest -q -s`. Expected target: 10 passed. Tests use the isolated `railslot_test` database and isolated Redis keys, not your demo records.
7. Import `docs/RailSlot.postman_collection.json` as a single file in Postman (not the project folder). On an idle waiting room, run the 14 requests once in order. A competing hold is expected to return HTTP 409. Do not publish runner variables or tokens.

Stop without deleting data: `docker compose stop`. Restart: `docker compose up -d --wait`. Do not use `down -v` unless intentionally deleting RailSlot's database. Keep UrbanNest's folders and volumes separate. `.env` is private; setup creates random credentials automatically.

## Design

![Architecture](docs/architecture.png)

The React application calls FastAPI through Nginx `/api`. FastAPI validates input, hashes passwords using salted PBKDF2-HMAC-SHA256, and issues expiring HS256 JWTs. Redis caches the immutable demo schedule for 60 seconds, manages a FIFO waiting room using sorted sets and an atomic Lua script (five concurrent admission leases per train, 90 seconds each), and enforces a fixed-window limit of 12 hold attempts per user per 60 seconds. Seat inventory is not cached. The browser polls every two seconds; this is not WebSocket push.

MySQL is the source of truth for seat state. `SELECT ... FOR UPDATE` locks the requested seat row before inspecting its status and writing a hold. The winner commits before another request can inspect the row. Expired holds become available logically and can be reclaimed under the same lock; no background scheduler is needed. Confirmation locks the seat and inserts a booking in the same transaction; `UNIQUE(hold_id)` and replay handling prevent duplicate confirmation. Cancellation locks the seat then booking, marks the record cancelled and releases the seat atomically. A cancelled booking remains in history. Each booking covers one seat. Admission is required to create a hold, but confirmation only requires a valid unexpired owned hold.

![ER diagram](docs/er-diagram.png)

## API

| Method | Route | Purpose |
|---|---|---|
| GET | /health | MySQL and Redis health |
| POST | /auth/register | Create account |
| POST | /auth/login | Obtain JWT |
| GET | /trips | Search by origin, destination, IST date |
| GET | /trips/{trip_id}/seats | Effective seat status |
| POST | /trips/{trip_id}/queue | Join FIFO waiting room |
| GET | /trips/{trip_id}/queue | Poll queue and admission lease |
| POST | /trips/{trip_id}/holds | Reserve one seat for 120 seconds |
| POST | /holds/{hold_id}/confirm | Confirm or replay booking |
| GET | /bookings | Own booking history |
| POST | /bookings/{booking_id}/cancel | Cancel own booking |

## Verified local results — 15 December 2026

| Check | Observed result |
|---|---|
| Docker | API, frontend, MySQL 8.4 and Redis all healthy |
| Pytest (live MySQL/Redis) | 10 passed, 1 deprecation warning, 6.88 s |
| Simultaneous seat holds | 5 requests: 1 HTTP 201, 4 HTTP 409 (passing test assertion) |
| Simultaneous confirmation | 4 responses, 1 booking ID and 1 database row (passing test assertion) |
| Redis FIFO / throttle | 5 admitted; sixth before seventh; 13th attempt rejected (passing test assertion) |
| Postman functional run | 14 requests, 21/21 assertions, 0 failures/errors, 57 ms average response, 4.192 s total |
| Browser and demo | Booking, history, competing hold rejection, duplicate confirmation and cancellation/seat release |
| GitHub Actions | Pending upload and verification |

The original smoke run was 7 passed, 3 skipped using SQLite and a fake queue. The later local Docker test run passed all ten tests, including the three live-service tests. The concurrency counts above come from the assertions in the supplied test code, supported by the aggregate passing run, not a separate load benchmark. The Postman timing is one local functional run, not production latency or throughput. See [test evidence](docs/test-evidence.md).

### Screenshots

**Homepage**

![homepage](docs/screenshots/homepage.png)

**Booking Confirmation**

![booking-confirmation](docs/screenshots/booking-confirmation.png)

**Booking History**

![booking-history](docs/screenshots/booking-history.png)

**Demo**

![demo](docs/screenshots/demo.png)

**Postman**

![postman](docs/screenshots/postman.png)

**Pytest Docker**

![pytest-docker](docs/screenshots/pytest-docker.png)

**Swagger**

![swagger](docs/screenshots/swagger.png)

The schedule seeds 12 trips and 288 seats on first startup for three fictional days; the demo does not advance dates automatically. The database uses a single API instance, one seat per booking, no payments, no real railway data, no admin interface, no refresh tokens, and no public deployment. Queue state is disposable Redis memory; an outage fails hold admission closed. Rate limiting is per authenticated user for hold requests only, not a general abuse-defense system. Queue polling is not a guaranteed production-scale waiting room. Production would need migrations, observability, TLS, abuse protection, durable queue recovery, accessibility/security review, distributed load tests and real inventory integrations.

## Learning resources
- Python: https://docs.python.org/3/tutorial/
- HTTP: https://developer.mozilla.org/en-US/docs/Web/HTTP
- FastAPI: https://fastapi.tiangolo.com/tutorial/
- SQLAlchemy: https://docs.sqlalchemy.org/en/20/tutorial/
- MySQL locking reads: https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html
- Redis sorted sets: https://redis.io/docs/latest/develop/data-types/sorted-sets/
- React: https://react.dev/learn
- Docker Compose: https://docs.docker.com/compose/
- Pytest: https://docs.pytest.org/en/stable/getting-started.html
- GitHub Actions: https://docs.github.com/en/actions

## GitHub upload (after verification)

Create a new empty repository named RailSlot. From this folder: `git init -b main`, `git add .`, `git status`, check `.env` is not staged, `git commit -m "Build RailSlot railway booking demo"`, `git remote add origin https://github.com/YOUR_USERNAME/RailSlot.git`, `git push -u origin main`. The workflow builds Docker services and runs tests. Only report CI success after the green check appears. The local screenshots are included; add CI evidence only after it passes. Never include tokens or real credentials.
