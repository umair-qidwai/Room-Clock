"""Bounded, local-only browser health observations (not proof of rendering)."""
import json
import os
from pathlib import Path
import stat
import threading
import time

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from fastapi.responses import FileResponse


Age = Annotated[float, Field(ge=0, le=604800000, allow_inf_nan=False)]
ClockTime = Annotated[str, Field(pattern=r'^(?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?$')]


class Telemetry(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    client_id: Annotated[str, Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')]
    event: Literal['boot', 'heartbeat', 'hidden', 'visible', 'freeze', 'resume',
                   'error', 'recovered', 'recovery-failed']
    visible: bool
    tick_age_ms: Age | None
    frame_age_ms: Age | None
    secure_context: bool
    wake_lock_supported: bool
    wake_lock_held: bool
    displayed_time: ClockTime | None
    expected_time: ClockTime | None
    timer_gap_ms: Age | None = None
    recovery_reason: Literal['stale-tick', 'stale-digits', 'timer-gap', 'frame-gap'] | None = None
    errors: Annotated[int, Field(ge=0, le=1000000)]


async def read_telemetry(request: Request):
    # No automatic body/model parameter: reject oversized streams BEFORE JSON parsing.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise HTTPException(413, 'Diagnostics body too large')
        body.extend(chunk)
    try:
        return Telemetry.model_validate_json(bytes(body), strict=True)
    except ValidationError as exc:
        # Do not echo arbitrary input (URLs, error strings, or secrets).
        raise HTTPException(422, 'Invalid display telemetry') from exc


class DisplayHealthStore:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get(
            'ROOM_CLOCK_DIAGNOSTICS_FILE',
            Path.home() / '.config/room-clock/display-health.jsonl'))
        self.lock = threading.Lock()
        self.events = []
        self.clients = {}

    def record(self, telemetry):
        with self.lock:
            event = {**telemetry, 'received_at': time.time()}
            client_id = event['client_id']
            self.clients.pop(client_id, None)
            self.clients[client_id] = (event, time.monotonic())
            if len(self.clients) > 4:
                evicted = next(iter(self.clients))
                del self.clients[evicted]
                self.events = [e for e in self.events if e['client_id'] != evicted]
            self.events.append(event)
            self.events = self.events[-120:]
            try:
                self._append_log(event)
            except (OSError, ValueError):
                # Diagnostics must never take the clock UI down. No log reads or
                # recovery from disk: persisted content is not trusted status.
                pass

    def _append_log(self, event):
        line = (json.dumps(event, separators=(',', ':'), allow_nan=False) + '\n').encode()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if os.fstat(directory).st_uid != os.getuid():
                raise OSError('Diagnostics directory is not owned by this user')
            os.fchmod(directory, 0o700)
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            descriptor = os.open(self.path.name, flags, 0o600, dir_fd=directory)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                    raise OSError('Diagnostics target must be an owned regular file without links')
                os.fchmod(descriptor, 0o600)
                if info.st_size + len(line) > 256 * 1024:
                    os.replace(self.path.name, self.path.name + '.1',
                               src_dir_fd=directory, dst_dir_fd=directory)
                    os.close(descriptor)
                    descriptor = -1
                    descriptor = os.open(self.path.name, flags | os.O_EXCL, 0o600,
                                         dir_fd=directory)
                with os.fdopen(descriptor, 'ab') as output:
                    descriptor = -1
                    output.write(line)
            finally:
                if descriptor != -1:
                    os.close(descriptor)
        finally:
            os.close(directory)

    def status(self):
        with self.lock:
            now = time.monotonic()
            clients = []
            for event, seen in self.clients.values():
                age = max(0, (now - seen) * 1000)
                status = ('unknown/background/suspended' if age > 90000 else
                          'background' if not event['visible'] else 'reporting')
                clients.append({**event, 'last_seen_age_ms': age, 'status': status})
            return {
                'clients': clients, 'events': [dict(event) for event in self.events],
                'stale_heartbeat_meaning': 'unknown/background/suspended; not confirmed frozen',
                'signal_ages_meaning': 'client-reported ages at receipt; not proof of painted pixels',
            }


store = DisplayHealthStore()


def create_display_health_router(static):
    router = APIRouter()

    @router.get('/api/display-health')
    def get_health(response: Response):
        response.headers['Cache-Control'] = 'no-store'
        return store.status()

    @router.post('/api/display-health')
    def post_health(payload: Telemetry = Depends(read_telemetry)):
        store.record(payload.model_dump())
        return {'ok': True}

    @router.get('/display-health.js')
    def health_script():
        path = Path(static) / 'display-health.js'
        if not path.is_file():
            raise HTTPException(404, 'Display health script unavailable')
        return FileResponse(path, media_type='text/javascript',
                            headers={'Cache-Control': 'no-store'})

    return router
