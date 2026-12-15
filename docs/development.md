# Development notes

## Tests

Python and Node checks need no browser:

```sh
.venv/bin/pip install -r requirements-dev.txt
for t in test_app test_usage_monitor test_display_health; do .venv/bin/python -m unittest discover -s tests -p "$t.py"; done
for t in tests/test_*.js; do node "$t"; done
```

Browser tests need Playwright and Chromium (`CHROMIUM_PATH` overrides discovery):

```sh
timeout --kill-after=5s 295s .venv/bin/python -m unittest discover -s tests -p test_browser.py -v
```

Run one Uvicorn worker only; routine locking and state files are per process.

## API

- `GET /api/state`: everything the page shows.
- `GET /api/weather`: daily and hourly forecast.
- `POST /api/room/toggle`, `/api/morning`, `/api/night`: Home Assistant actions.
- `GET /api/usage`, `/api/usage/health`: AI usage values and per-provider status.
- `GET /api/display-health`: recent display heartbeat reports.

## AI usage collector

`usage_monitor.py`, enabled by `AI_USAGE_LOCAL=1`.

- Codex: the official `codex app-server` (`account/read`, `account/rateLimits/read`).
- Claude: the official `claude auth status` keeps the sign-in fresh. A read-only request then gets subscription usage from Anthropic's OAuth usage endpoint. That endpoint is undocumented and may change.
- Polls every 5 minutes (minimum). Backs off at least 15 minutes when rate-limited or refused. Keeps the last good values in `~/.config/room-clock/ai-usage-state.json`.
- `CODEX_CMD`, `CLAUDE_CMD`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and `AI_USAGE_STATE_FILE` override the defaults.
- `AI_USAGE_URL` reads a separate monitor with the same `/api/usage` format instead. It takes priority.

## Routines

The timezone defaults to `America/New_York` (`ROOM_CLOCK_TIMEZONE`). The morning state resets at midnight; the night state resets at noon.

- Tapping the Shuruq greeting runs the morning automation and shows weather for two minutes.
- At Isha iqama + 20 minutes, tapping the night greeting runs the night automation.
- These are taps in the browser, not a background scheduler. A routine whose outcome is unknown is never retried automatically.

## Display freeze diagnostics

While visible, the page checks clock ticks, timers and animation frames every five seconds. If it detects stale digits or stalled execution, it repaints, at most once a minute. It never reloads the page.

Heartbeats go to this server every 30 seconds. They're logged to `~/.config/room-clock/display-health.jsonl` (override with `ROOM_CLOCK_DIAGNOSTICS_FILE`) and readable at `/api/display-health`. A missing heartbeat means unknown or suspended, not proof of a frozen screen. Nothing is sent outside your network.
