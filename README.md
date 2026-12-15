# Room Clock

Give an old phone a quiet new job: a large, dark room clock with optional Home Assistant controls, weather, and AI usage rings.

- Readable 12-hour clock and date, with landscape and portrait layouts.
- Swipe vertically between clock-only and widgets; widgets show usage and weather summary/hourly forecasts.
- Optional morning/night greetings and routines, plus a room switch.
- Bundled fonts and icons; no accounts or integrations needed for the clock.

## Run it

Requires **Python 3.11+**, Git, and a modern browser.

```sh
git clone https://github.com/umair-qidwai/Room-Clock.git
cd Room-Clock
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8780
```

Open **http://localhost:8780**. For another device on your trusted network, use `--host 0.0.0.0` and open `http://<server-address>:8780` instead.
Run only one Uvicorn instance with one worker; routine locking and state-file updates are process-local.

## Optional configuration

Copy the blank template outside the repository, then edit it with your own settings:

```sh
mkdir -p "$HOME/.config/room-clock"
cp .env.example "$HOME/.config/room-clock/env"
chmod 600 "$HOME/.config/room-clock/env"
```

See [.env.example](.env.example) for optional Home Assistant entities, AI usage, greetings, and timezone settings. Blank integrations stay disabled. The app reads process environment variables, **not `.env` files automatically**. Source only your own trusted file before starting:

```sh
set -a
. "$HOME/.config/room-clock/env"
set +a
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8780
```

The configured timezone defaults to `America/New_York`; morning state follows the calendar day, while night state uses a noon-to-noon cycle. Tapping the Shuruq greeting requests the morning routine and shows the weather widget beside the time for two minutes before returning to AI usage. Tap weather to expand it without restarting the timer. A pending morning greeting requests the routine and dismisses at noon. At Isha iqama + 20 minutes, tapping the night greeting requests the routine, then returns to clock-only after acceptance. These are browser-driven prompts, not a background scheduler or a guarantee that Home Assistant finished a routine.

Keep the browser active. Screen wake lock requires a supported browser and secure localhost/HTTPS; the OS can still suspend it. **Controls are unauthenticated: use a trusted network only, not public Internet exposure.**
Forwarded AI usage JSON must not include credentials, tokens, or other secrets.

For Linux boot startup, see the supplied [systemd user service](systemd/room-clock.service). It assumes `~/Room-Clock`, loads the private env file above, and listens on localhost; adjust paths if needed.

## AI usage rings (optional)

Shows how much of your ChatGPT/Codex and Claude **subscription** limits are left (5 hour and weekly). It uses each provider's official command-line sign-in, not API keys, and never runs a model.

1. Install the CLI for each provider you use: [Codex](https://github.com/openai/codex) and [Claude Code](https://docs.anthropic.com/en/docs/claude-code/setup).
2. Sign in once, as the same user that runs Room Clock:

   ```sh
   codex login --device-auth
   claude auth login
   ```

3. Add to your env file and restart: `AI_USAGE_LOCAL=1`. Use `AI_USAGE_PROVIDERS=codex` (or `claude`) if you only have one.

Room Clock checks each provider every 5 minutes, backs off when a provider refuses, and keeps the last good values in `~/.config/room-clock/ai-usage-state.json`. `GET /api/usage` returns the same numbers (handy for Home Assistant REST sensors) and `GET /api/usage/health` shows each provider's status. If a ring turns grey and health says `needs_login`, run that provider's sign-in command again on the clock device.

The Claude reading uses an undocumented subscription usage endpoint (also used by open-source quota apps). It may change or be refused.

**Android (Termux):** `pkg install codex` works directly. Claude Code has no Android build; install `glibc-repo` then `glibc-runner`, download the `linux-arm64` Claude binary, and set `CLAUDE_CMD="grun /path/to/claude"`.

Already run a separate monitor with the same `/api/usage` format? Set `AI_USAGE_URL` instead; it takes priority over `AI_USAGE_LOCAL`.

## Display freeze diagnostics

The page includes a lightweight watchdog: every five seconds, while visible, it checks clock ticks, displayed digits, timer delays, and animation-frame callbacks. Persistent stale digits or delayed execution trigger the existing dashboard recovery (repaint and reset transient touch state), at most once per minute. Normal minute-boundary races and hidden pages do not trigger recovery. It does not reload the page, reset daily completion, or automatically retry uncertain control requests.

Best-effort telemetry is sent to this server every 30 seconds and on lifecycle/error/recovery events. `GET /api/display-health` shows recent reports; a missing heartbeat means unknown/background/suspended, **not proof of a frozen screen**. Animation-frame callbacks and DOM values are signals, not verification that physical pixels updated. No external telemetry service is used. The bounded private log defaults to `~/.config/room-clock/display-health.jsonl` (override `ROOM_CLOCK_DIAGNOSTICS_FILE`); one rotated copy is retained. Reports contain clock/lifecycle/support flags and counters, not credentials, full URLs, or exception messages. Like the controls, this endpoint is for a trusted LAN only.

After deploying, reload the phone's existing window once to load the watchdog. A fully suspended or wedged Chrome process cannot reliably execute its own watchdog; that still requires Android/browser diagnostics and an authorized external recovery mechanism.

## Tests

Run from the repository root; Python and Node checks do not require Chrome:

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -p test_app.py -v
node tests/test_ui.js
node tests/test_clock_recovery.js
node tests/test_display_health.js
.venv/bin/python -m unittest discover -s tests -p test_display_health.py -v
node tests/test_frontend.js
```

Optional browser tests require Playwright (included in dev requirements) and Chromium. `CHROMIUM_PATH` can override automatic browser discovery. Tests use mock API responses; on Linux, run with a time limit:

```sh
timeout --kill-after=5s 295s .venv/bin/python -m unittest discover -s tests -p test_browser.py -v
```

## License

Application: [MIT](LICENSE). The fallback embedded clock font derives from Liberation Fonts and retains its [SIL Open Font License and notices](clock-font-LICENSE.txt). Bundled Fredoka retains its [SIL Open Font License](fredoka-font-LICENSE.txt).
