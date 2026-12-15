# Room Clock

Turn an old Android phone into a big, dark bedside clock. Optional extras: weather, a light switch and routines from Home Assistant, and rings showing how much of your ChatGPT/Codex and Claude plan limits are left.

The clock itself needs no accounts. Use it on your home network only: the controls have no password.

## 1. On the phone (once)

From [F-Droid](https://f-droid.org) (not the Play Store), install **Termux** and **Termux:Boot**. Open Termux:Boot once so it can run at startup.

Then turn on SSH so you can do the rest from your computer. In Termux:

```sh
pkg install -y openssh termux-services
passwd    # pick a password for SSH
whoami    # your username, e.g. u0_a263
```

Close Termux fully (type `exit`), reopen it, and run `sv-enable sshd`. Find the phone's IP in Android's Wi-Fi settings.

## 2. Connect from your computer

```sh
ssh-copy-id -p 8022 <username>@<phone-ip>   # optional: log in with your key
ssh -p 8022 <username>@<phone-ip>
```

Every step below runs in this SSH session (or straight in Termux, if you prefer).

## 3. Install

```sh
pkg install -y python git rust
git clone https://github.com/umair-qidwai/Room-Clock.git
cd Room-Clock
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The first `pip install` can take several minutes; some parts compile on the phone.

## 4. Start on boot

```sh
mkdir -p $PREFIX/var/service/room-clock ~/.termux/boot
cat > $PREFIX/var/service/room-clock/run <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
cd /data/data/com.termux/files/home/Room-Clock
ENV=/data/data/com.termux/files/home/.config/room-clock/env
[ -f "$ENV" ] && { set -a; . "$ENV"; set +a; }
exec .venv/bin/uvicorn app:app --host 0.0.0.0 --port 8780 --no-access-log 2>&1
EOF
chmod +x $PREFIX/var/service/room-clock/run
printf '#!/data/data/com.termux/files/usr/bin/sh\ntermux-wake-lock\n. $PREFIX/etc/profile.d/start-services.sh\n' > ~/.termux/boot/start-room-clock
chmod +x ~/.termux/boot/start-room-clock
sv-enable room-clock
```

On the phone, open `http://localhost:8780` in Chrome and choose **Add to Home screen** for a full-screen clock. Swipe up and down to switch between clock-only and widgets.

## 5. Settings (optional)

Everything is off until you fill it in:

```sh
mkdir -p ~/.config/room-clock
cp ~/Room-Clock/.env.example ~/.config/room-clock/env
chmod 600 ~/.config/room-clock/env
nano ~/.config/room-clock/env
sv restart room-clock
```

**Home Assistant:** set `HASS_URL`, a long-lived `HASS_TOKEN`, and the entities you want (weather, a light switch, morning/night automations). See [.env.example](.env.example).

## 6. AI usage rings (optional)

Shows your ChatGPT/Codex and Claude subscription limits (5 hour and weekly). It uses your normal sign-in, not an API key, and never runs a model. Set up only the ones you use.

**Codex:**

```sh
pkg install -y codex
codex login --device-auth
```

**Claude:** Claude Code has no Android version, so this runs the regular Linux version through `grun`, a Termux tool that supplies what normal Linux programs expect:

```sh
pkg install -y glibc-repo && pkg install -y glibc-runner nodejs
mkdir -p ~/.local/share/claude-code && cd ~/.local/share/claude-code
npm pack @anthropic-ai/claude-code-linux-arm64 && tar xzf anthropic-ai-claude-code-linux-arm64-*.tgz --strip-components=1 package/claude && rm *.tgz
grun ./claude auth login
```

Each sign-in prints a link: open it in any browser and finish there. Over SSH, connect with `ssh -t` so the prompts work.

Then add to `~/.config/room-clock/env` and run `sv restart room-clock`:

```sh
AI_USAGE_LOCAL=1
AI_USAGE_PROVIDERS=codex,claude   # only the ones you signed in to
CLAUDE_CMD="grun /data/data/com.termux/files/home/.local/share/claude-code/claude"
```

Checks run every 5 minutes. A grey ring usually means a sign-in expired: run that login command again. Home Assistant can read the same numbers from `http://<phone-ip>:8780/api/usage`.

## Updating

```sh
cd ~/Room-Clock && git pull && .venv/bin/pip install -r requirements.txt && sv restart room-clock
```

Then reload the page in Chrome.

## Other devices (Pi, PC, Mac)

Needs Python 3.11+ and Git:

```sh
git clone https://github.com/umair-qidwai/Room-Clock.git && cd Room-Clock
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
set -a; [ -f ~/.config/room-clock/env ] && . ~/.config/room-clock/env; set +a
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8780
```

Settings work as in step 5. For AI usage, install the [Codex CLI](https://github.com/openai/codex) and/or [Claude Code](https://docs.anthropic.com/en/docs/claude-code/setup) normally, sign in (over SSH works too), and set `AI_USAGE_LOCAL=1`. To start on boot on Linux, see [systemd/room-clock.service](systemd/room-clock.service).

## More

- [docs/development.md](docs/development.md): tests, API, routine timing and freeze diagnostics.
- License: [MIT](LICENSE). Bundled fonts keep their own licenses ([clock font](clock-font-LICENSE.txt), [Fredoka](fredoka-font-LICENSE.txt)).
