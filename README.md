# Room Clock

Turn an old phone into a big, dark bedside clock. Optional extras: weather, a light switch and routines from Home Assistant, and rings showing how much of your ChatGPT/Codex and Claude plan limits are left.

The clock works with no accounts or setup.

## Quick start

Needs Python 3.11+ and Git.

```sh
git clone https://github.com/umair-qidwai/Room-Clock.git
cd Room-Clock
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8780
```

Open `http://<this-device>:8780` in a browser. Swipe up and down to switch between clock-only and widgets.

Use it on your home network only: the controls have no password.

## Settings (optional)

Everything is off until you fill it in.

```sh
mkdir -p ~/.config/room-clock
cp .env.example ~/.config/room-clock/env
chmod 600 ~/.config/room-clock/env
```

Edit that file, then start the clock with it loaded:

```sh
set -a; . ~/.config/room-clock/env; set +a
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8780
```

**Home Assistant:** set `HASS_URL`, a long-lived `HASS_TOKEN`, and the entities you want (weather, a light switch, morning/night automations). See [.env.example](.env.example).

## AI usage rings (optional)

Shows your ChatGPT/Codex and Claude subscription limits (5 hour and weekly). It uses your normal sign-in, not an API key, and never runs a model.

1. Install the tools you use: [Codex CLI](https://github.com/openai/codex) and/or [Claude Code](https://docs.anthropic.com/en/docs/claude-code/setup).
2. Sign in once on the clock device:

   ```sh
   codex login --device-auth
   claude auth login
   ```

3. Add `AI_USAGE_LOCAL=1` to your settings file and restart. Only use one? Also add `AI_USAGE_PROVIDERS=codex` (or `claude`).

Checks run every 5 minutes. A grey ring usually means that sign-in expired: run step 2 again. Home Assistant can read the same numbers from `/api/usage`.

## Android phone

See [docs/android.md](docs/android.md) for running it on the phone itself with Termux. Most of the setup can be done from your computer over SSH.

## More

- [docs/development.md](docs/development.md): tests, API endpoints, routine timing and freeze diagnostics.
- License: [MIT](LICENSE). Bundled fonts keep their own licenses ([clock font](clock-font-LICENSE.txt), [Fredoka](fredoka-font-LICENSE.txt)).
