# Running on an Android phone

Room Clock runs inside Termux on the phone and shows in Chrome on the same phone. Tested on a OnePlus 5T (Android 10).

## 1. Install the apps

From [F-Droid](https://f-droid.org) (not the Play Store versions), install **Termux** and **Termux:Boot**. Open Termux:Boot once so Android lets it run at startup.

## Optional: do the rest from your computer

Typing on a phone is slow. Turn on SSH once in Termux, then run every remaining step from your computer:

```sh
pkg install -y openssh termux-services
passwd    # pick a password for SSH
whoami    # your username, e.g. u0_a263
```

Close Termux fully (type `exit`), reopen it, and run `sv-enable sshd`. SSH now stays on while Termux runs.

Find the phone's IP in Android's Wi-Fi settings, then from your computer:

```sh
ssh-copy-id -p 8022 <username>@<phone-ip>   # optional: log in with your key
ssh -p 8022 <username>@<phone-ip>
```

Step 3 also starts SSH on boot. AI usage sign-in (step 4) works over SSH too: use `ssh -t`, open the link it prints in any browser, and enter the code.

Only the app installs, opening Termux:Boot, and adding Chrome to the home screen need the phone in your hand.

## 2. Install Room Clock

In Termux (or over SSH):

```sh
pkg install -y python git rust termux-services
git clone https://github.com/umair-qidwai/Room-Clock.git
cd Room-Clock
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The first `pip install` can take several minutes because some parts are compiled on the phone.

Optional settings go in `~/.config/room-clock/env`, as in the main [README](../README.md#settings-optional).

## 3. Start on boot

Create the service:

```sh
mkdir -p $PREFIX/var/service/room-clock
cat > $PREFIX/var/service/room-clock/run <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
cd /data/data/com.termux/files/home/Room-Clock
ENV=/data/data/com.termux/files/home/.config/room-clock/env
[ -f "$ENV" ] && { set -a; . "$ENV"; set +a; }
exec .venv/bin/uvicorn app:app --host 0.0.0.0 --port 8780 --no-access-log 2>&1
EOF
chmod +x $PREFIX/var/service/room-clock/run
```

Start the service manager at boot:

```sh
mkdir -p ~/.termux/boot
printf '#!/data/data/com.termux/files/usr/bin/sh\ntermux-wake-lock\n. $PREFIX/etc/profile.d/start-services.sh\n' > ~/.termux/boot/start-room-clock
chmod +x ~/.termux/boot/start-room-clock
```

If you haven't yet, close and reopen Termux once. Then run `sv-enable room-clock`. Open `http://localhost:8780` in Chrome and use **Add to Home screen** for a full-screen app.

Restart after changing settings: `sv restart room-clock`.

## 4. AI usage on the phone (optional)

Codex has a Termux package:

```sh
pkg install -y codex
codex login --device-auth
```

Claude Code has no Android version. The regular Linux (arm64) version runs through `grun`, a Termux tool that provides the system library normal Linux programs expect:

```sh
pkg install -y glibc-repo && pkg install -y glibc-runner nodejs
mkdir -p ~/.local/share/claude-code && cd ~/.local/share/claude-code
npm pack @anthropic-ai/claude-code-linux-arm64 && tar xzf anthropic-ai-claude-code-linux-arm64-*.tgz --strip-components=1 package/claude && rm *.tgz
grun ./claude auth login
```

Then add to `~/.config/room-clock/env`:

```sh
AI_USAGE_LOCAL=1
CLAUDE_CMD="grun /data/data/com.termux/files/home/.local/share/claude-code/claude"
```

and run `sv restart room-clock`.

## Updating

```sh
cd ~/Room-Clock && git pull && .venv/bin/pip install -r requirements.txt && sv restart room-clock
```

Then reload the page in Chrome.
