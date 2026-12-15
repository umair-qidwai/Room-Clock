"""Optional built-in AI subscription usage collector.

Reads Codex and Claude plan limits through each provider's official CLI login.
No browser, no model turns, no API keys. Enabled with AI_USAGE_LOCAL=1.
"""
import asyncio
import json
import logging
import math
import os
import shlex
import signal
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("room-clock.usage")
PROVIDERS = ("codex", "claude")
WINDOWS = ("five_hour", "weekly")
POLL_SECONDS = 300


class CollectorError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def classified_error(raw):
    # Never surface provider stderr or raw API errors; they can contain secrets.
    text = str(raw).lower()
    if any(x in text for x in ("429", "too many requests", "rate limit exceeded", "rate limited", "rate-limited")):
        return CollectorError("rate_limited", "Provider rate-limited usage reads; backing off.")
    if any(x in text for x in ("403", "cloudflare", "challenge", "forbidden")):
        return CollectorError("blocked", "Provider denied access; not proof of a logout.")
    if any(x in text for x in ("401", "unauthorized", "credentials", "not logged", "not signed", "log in", "login", "token expired", "authentication")):
        return CollectorError("needs_login", "Official CLI sign-in is required or has expired.")
    return CollectorError("error", "CLI usage request failed; cached values retained.")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def empty_windows():
    return {f"{w}_{f}": None for w in WINDOWS for f in ("used", "remaining", "reset")}


def numeric(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def timestamp(value):
    if value is None:
        return None
    if numeric(value):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    raise ValueError("Invalid provider timestamp")


def map_windows(windows, duration_key):
    out = empty_windows()
    for window in windows:
        if not isinstance(window, dict):
            continue
        duration, used = window.get(duration_key), window.get("usedPercent")
        if not numeric(duration) or not numeric(used) or not 0 <= used <= 100:
            continue
        prefix = next((n for n, m in (("five_hour", 300), ("weekly", 10080)) if abs(duration - m) <= m * .05), None)
        if not prefix:
            continue
        out[f"{prefix}_used"] = float(used)
        out[f"{prefix}_remaining"] = 100.0 - used
        out[f"{prefix}_reset"] = timestamp(window.get("resetsAt"))
    if all(out[f"{w}_used"] is None for w in WINDOWS):
        raise ValueError("No recognized quota windows in provider response")
    return out


def parse_codex(payload):
    rate = payload.get("rateLimits") or (payload.get("rateLimitsByLimitId") or {}).get("codex") or {}
    out = map_windows([rate.get("primary"), rate.get("secondary")], "windowDurationMins")
    out["source"] = "codex-app-server"
    return out


def parse_claude_oauth(payload, now=None):
    if not isinstance(payload, dict):
        raise ValueError("Invalid Claude usage object")
    windows = [{"usedPercent": row.get("utilization"), "windowMinutes": minutes, "resetsAt": row.get("resets_at")}
               for key, minutes in (("five_hour", 300), ("seven_day", 10080))
               if isinstance(row := payload.get(key), dict)]
    out = map_windows(windows, "windowMinutes")
    out["source"] = "claude-oauth"
    out["last_provider_update"] = timestamp(now) if now else utc_now()
    return out


def command(env_name, default):
    # Allows wrappers such as "grun /path/to/claude" on Android/Termux.
    return shlex.split(os.environ.get(env_name, "").strip() or default)


async def stop_process(proc):
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except asyncio.TimeoutError:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.wait()


async def spawn(*args, env=None):
    try:
        return await asyncio.create_subprocess_exec(
            *map(str, args), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env=env, start_new_session=True, limit=8 * 1024 * 1024)
    except (OSError, ValueError) as exc:
        raise CollectorError("error", "Provider CLI is not installed or not on PATH.") from exc


async def rpc(proc, request):
    proc.stdin.write((json.dumps(request) + "\n").encode())
    await proc.stdin.drain()
    for _ in range(1000):
        line = await proc.stdout.readline()
        if not line:
            raise CollectorError("error", "Codex app-server closed before returning usage.")
        row = json.loads(line)
        if row.get("id") != request["id"]:
            continue
        if row.get("error"):
            raise classified_error(row["error"])
        return row.get("result") or {}
    raise CollectorError("error", "Codex returned too many unrelated notifications.")


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


async def fetch_codex(auth_dir=None, timeout=60):
    auth = Path(auth_dir) if auth_dir is not None else codex_home()
    if not (auth / "auth.json").is_file():
        raise CollectorError("needs_login", "Sign in once with: codex login --device-auth")
    proc = await spawn(*command("CODEX_CMD", "codex"), "app-server", env={**os.environ, "CODEX_HOME": str(auth)})
    try:
        async with asyncio.timeout(timeout):
            await rpc(proc, {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "room_clock", "version": "1.0.0"}, "capabilities": {}}})
            proc.stdin.write(b'{"method":"initialized","params":{}}\n')
            await proc.stdin.drain()
            account = await rpc(proc, {"id": 2, "method": "account/read", "params": {"refreshToken": False}})
            if not account.get("account"):
                raise CollectorError("needs_login", "Codex CLI is not signed in to a ChatGPT account.")
            out = parse_codex(await rpc(proc, {"id": 3, "method": "account/rateLimits/read", "params": {}}))
            out["last_provider_update"] = utc_now()
            return out
    except asyncio.TimeoutError as exc:
        raise CollectorError("error", "Codex app-server usage request timed out.") from exc
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise CollectorError("error", "Codex returned an unrecognized quota response.") from exc
    finally:
        await stop_process(proc)


async def fetch_claude(auth_dir=None, timeout=60):
    auth = Path(auth_dir) if auth_dir is not None else claude_home()
    if not (auth / ".credentials.json").is_file():
        raise CollectorError("needs_login", "Sign in once with: claude auth login")
    # The unmodified official CLI owns token refresh/rotation; never rotate it here.
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(auth), "CI": "true", "DISABLE_AUTOUPDATER": "1"}
    proc = await spawn(*command("CLAUDE_CMD", "claude"), "auth", "status", env=env)
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), timeout)
        status = json.loads(output)
        if not isinstance(status, dict) or not status.get("loggedIn"):
            raise CollectorError("needs_login", "Claude CLI sign-in is missing or expired; run claude auth login.")
        if proc.returncode:
            raise CollectorError("error", "Claude CLI could not verify or renew its login.")
    except asyncio.TimeoutError as exc:
        raise CollectorError("error", "Claude CLI authentication check timed out.") from exc
    except (ValueError, TypeError) as exc:
        raise CollectorError("error", "Claude CLI did not return structured authentication status.") from exc
    finally:
        await stop_process(proc)
    return await asyncio.to_thread(read_claude_oauth_usage, auth)


def read_claude_oauth_usage(auth):
    try:
        credentials = json.loads((auth / ".credentials.json").read_text())
        token = (credentials.get("claudeAiOauth") or {}).get("accessToken")
        if not isinstance(token, str) or not token:
            raise CollectorError("needs_login", "Claude CLI has no subscription sign-in.")
        request = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
            "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20",
            "Accept": "application/json", "User-Agent": "room-clock/1.0"})
        with urllib.request.urlopen(request, timeout=25) as response:
            body = response.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            raise CollectorError("error", "Claude usage response exceeded the safety limit.")
        return parse_claude_oauth(json.loads(body))
    except urllib.error.HTTPError as exc:
        raise classified_error(str(exc.code)) from None
    except (OSError, ValueError, TypeError, KeyError):
        raise CollectorError("error", "Claude usage request failed; cached values retained.") from None


FETCHERS = {"codex": fetch_codex, "claude": fetch_claude}


class UsageMonitor:
    """Polls providers in a background thread and keeps the last good values on disk."""

    def __init__(self, state_file, providers=PROVIDERS, fetchers=None, poll_seconds=POLL_SECONDS):
        self.state_file = Path(state_file)
        self.providers = tuple(p for p in providers if p in PROVIDERS)
        self.fetchers = fetchers or FETCHERS
        self.poll_seconds = max(POLL_SECONDS, int(poll_seconds))
        self.lock = threading.Lock()
        self.failures = {p: 0 for p in self.providers}
        try:
            saved = json.loads(self.state_file.read_text())
            saved = saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            saved = {}
        self.state = {p: {**empty_windows(), "last_provider_update": None, "last_detected_change": None,
                          **(saved.get(p) if isinstance(saved.get(p), dict) else {}), "status": "starting", "error": None}
                      for p in self.providers}
        self.thread = None

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.state))

    def health(self):
        snap = self.snapshot()
        return {"collector": "room-clock", "poll_seconds": self.poll_seconds,
                **{p: {k: snap[p].get(k) for k in ("status", "error", "last_provider_update", "last_checked", "next_check")}
                   for p in self.providers}}

    def save(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump(self.state, output, indent=2)
            output.write("\n")
        tmp.replace(self.state_file)

    async def run_once(self, provider):
        checked = utc_now()
        try:
            updates = await self.fetchers[provider]()
            if not isinstance(updates, dict) or not updates.get("last_provider_update") or not any(
                    numeric(updates.get(k)) and 0 <= updates[k] <= 100 for k in ("five_hour_remaining", "weekly_remaining")):
                raise CollectorError("error", "Collector returned no fresh quota measurement.")
            status, error, delay = "ok", None, self.poll_seconds
            self.failures[provider] = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = exc if isinstance(exc, CollectorError) else CollectorError("error", "Collector failed; cached values retained.")
            updates, status, error = {}, err.kind, str(err)
            self.failures[provider] += 1
            if err.kind == "needs_login":
                delay = 60  # local credential-file check only; no provider request
            else:
                floor = 900 if err.kind in ("blocked", "rate_limited") else self.poll_seconds
                delay = min(3600, floor * 2 ** min(self.failures[provider] - 1, 5))
            log.warning("%s usage status=%s", provider, err.kind)
        with self.lock:
            current = self.state[provider]
            if any(current.get(k) != v for k, v in updates.items() if k not in ("last_provider_update", "source")):
                current["last_detected_change"] = utc_now()
            current.update(updates, last_checked=checked, status=status, error=error,
                           next_check=(datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat())
            try:
                self.save()
            except OSError:
                log.exception("AI usage state could not be saved")
        return delay

    async def worker(self, provider):
        while True:
            await asyncio.sleep(await self.run_once(provider))

    async def run(self):
        await asyncio.gather(*(self.worker(p) for p in self.providers))

    def start(self):
        if self.thread is None and self.providers:
            self.thread = threading.Thread(target=asyncio.run, args=(self.run(),), name="ai-usage", daemon=True)
            self.thread.start()
        return self


def from_env():
    if os.environ.get("AI_USAGE_LOCAL", "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    providers = [p.strip() for p in os.environ.get("AI_USAGE_PROVIDERS", "codex,claude").split(",") if p.strip()]
    default_state = Path.home() / ".config" / "room-clock" / "ai-usage-state.json"
    return UsageMonitor(os.environ.get("AI_USAGE_STATE_FILE") or default_state, providers,
                        poll_seconds=os.environ.get("AI_USAGE_POLL_SECONDS", POLL_SECONDS))
