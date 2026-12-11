"""Durable delivery safeguards; no Mail retries after an ambiguous result."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def exclusive_run(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'refresh.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another dashboard refresh is running; this run was skipped')
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def verify_live(base_url: str, repo: Path, run_date: str, timeout: int = 600) -> dict:
    """Wait for both public data files to match this validated local build."""
    paths = ['data/dashboard-data.json', 'data/ships.csv']
    expected = {p: (repo / p).read_bytes() for p in paths}
    data = json.loads(expected[paths[0]])
    if data.get('meta', {}).get('sourceCaptureName') != f'SeaScoutShips-{run_date}.xlsx':
        raise RuntimeError('Refusing notification: local dashboard capture date is stale')
    deadline = time.monotonic() + timeout
    last_error = 'Deployment not checked'
    while True:
        try:
            for path in paths:
                request = urllib.request.Request(
                    base_url.rstrip('/') + '/' + path + '?verify=' + str(time.time_ns()),
                    headers={'Cache-Control': 'no-cache', 'User-Agent': 'NSSC-dashboard-verifier'})
                with urllib.request.urlopen(request, timeout=20) as response:
                    if response.read() != expected[path]:
                        raise RuntimeError(f'Published {path} does not match the current build')
            return {'status': 'verified live', 'capture': data['meta']['sourceCaptureName'],
                    'sha256': {p: hashlib.sha256(b).hexdigest() for p, b in expected.items()}}
        except Exception as exc:
            last_error = str(exc)
        if time.monotonic() >= deadline:
            raise RuntimeError('Public deployment verification failed: ' + last_error)
        time.sleep(min(15, max(0, deadline - time.monotonic())))


def guarded_delivery(root: Path, run_date: str, send) -> dict:
    """At most one automatic group attempt per date, including uncertain attempts.

    Caller holds exclusive_run. Pending state is saved before Mail is invoked.
    A crash/timeout must be reviewed manually, never blindly retried.
    """
    path = root / run_date / 'group-delivery.json'
    if path.exists():
        previous = json.loads(path.read_text())
        if previous.get('status') == 'accepted_by_mail':
            return {'returncode': 0, 'delivery_status': 'duplicate suppressed', 'stderr': ''}
        raise RuntimeError('Previous group email attempt is unresolved; inspect Mail before retrying')
    state = {'status': 'pending', 'attempted_at': time.time(), 'run_date': run_date}
    atomic_json(path, state)
    try:
        result = send()
        state['status'] = 'accepted_by_mail' if result['returncode'] == 0 else 'needs_review'
        state['error'] = result.get('stderr', '')
        atomic_json(path, state)
        return dict(result, delivery_status=state['status'])
    except Exception as exc:
        state.update(status='needs_review', error=str(exc))
        atomic_json(path, state)
        raise
