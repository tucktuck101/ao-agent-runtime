# The Agent's clock can be fast-forwarded over the API, but only with the fake provider

An Agent started with `PUKUMAHI_FAST_FORWARD=1` runs on a `FastForwardClock` (the system clock plus a jump counter) and answers `POST /clock/advance {"seconds": n}` by moving it `n` seconds on and waking every sleeper that is then due. End-to-end scenarios use it to fire an hourly Schedule or end a 60-second retry wait at once; before it, `make e2e` waited minutes for real cron firings and backoff. Time still passes in real time, so everything not being fast-forwarded (Watches, Timers of a few seconds, restarts) behaves as in production.

- **It cannot be enabled by accident.** The switch is read once, at start, from the environment (`Settings`). It is refused unless `PUKUMAHI_PROVIDER=fake`, so an Agent with a real model never has it: the process exits with the reason instead of starting. Neither `compose.yaml` nor `.env.example` sets it; only the e2e stack writes it into its throwaway `.env`. A value other than `0`/`1` is an error rather than a guess. The Agent logs a warning at start when it is on. Without it the clock is the plain `SystemClock`, which has no `advance`, and the route answers 404 (the route's handler checks the clock, so no flag can switch it on at run time).
- **A fake-provider Agent is already a test double.** It answers from a script and calls no model; moving its clock gives an attacker on localhost nothing the unauthenticated API does not already give (`POST /messages`, `POST /tasks`), and the API refuses the Tool user and web pages like every other route.
- **The jumps live in memory.** A restarted Agent is back on the real time; storage keeps absolute timestamps, so Tasks due "in the future" of the jumped clock simply wait again. Scenarios that restart the Agent do not combine the two.
- **Advance after the wait exists.** A retry wait is `now + 10 s` measured when the attempt fails, a Timer is `now + n` when created. Advancing before then moves the start of the wait too. Scenarios advance after the `reply.retrying` event (by its `retry_in`) or after the Schedule is created. See `e2e/stack.py` for how scenarios (and the TUI scenario of #17) use it.

## Considered Options

- **A speed multiplier** (`PUKUMAHI_CLOCK_SPEED=60`: a minute passes per second). Rejected: every timer in the container runs fast at once (a `sleep 20` Tool call, the 15 s URL timeout, Watch polling), firings come when they come rather than when the test says, and scenarios that count firings (one Approval per hour) become racy.
- **A fixed start offset at boot** (`PUKUMAHI_CLOCK_OFFSET`). Rejected: it moves the whole run, not a wait, and cannot walk through a sequence of firings.
- **Only `ManualClock` in the container** (nothing moves unless advanced). Rejected: Timers of a few seconds, Watch polling and the health check would all need advancing, and a forgotten advance hangs a scenario instead of slowing it.
- **A signal or a file the Agent watches** instead of an API route. Rejected: the person-facing seams are the client API and the CLI; a file or signal needs a second channel in and cannot say when the Agent has applied it.

## Consequences

The production image contains the code, so what keeps it off is the start-up check, not a build flag. Adding any other test-only switch should follow the same rule: refused unless the provider is fake.
