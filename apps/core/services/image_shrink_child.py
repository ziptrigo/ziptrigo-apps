"""Running the image engine in a child process under a resource budget (issue #403).

`apps.core.services.image_shrink` decodes images strangers can send (an email to a task's address
is enough): JPEG, PNG, WebP and HEIC, the last through native code (libheif, libde265). Doing that
inside a queue worker risks the worker: a file that makes a native library crash, allocate until
the container is OOM-killed or spin would end the worker, and since the deployed supervisor
(`supervise.py`) restarts the whole container when any child exits, that is web downtime. So
`shrink_in_child` runs the engine in a short-lived `python -I` process under limits, the way
Receipts reads documents (`apps.receipts.services.documents`, which has the long reasoning; this is
a short copy, since core may not import a product):

- `RLIMIT_AS` (Linux only; macOS ignores it) = `IMAGE_SHRINK_MEMORY_MB`, `RLIMIT_CPU` =
  `IMAGE_SHRINK_CPU_SECONDS`, no core dumps, and a wall-clock timeout, `IMAGE_SHRINK_TIMEOUT_SECONDS`
  (2 to 3 times the CPU one: CPU time doesn't grow with host load, so it is what refuses a heavy
  file; the wall clock only catches a hang).
- Its own session, a minimal environment (no keys or database credentials), stderr dropped (it is
  unbounded and can echo the file), `oom_score_adj` 1000 (the kernel picks the child, not the
  worker, if the container's cgroup runs out first), and, when the worker is root, an unprivileged
  user (`IMAGE_SHRINK_CHILD_USER`, falling back to the worker's own if it may not switch).
- It prints `#started` once its limits are in force, so exit status 127 (glibc's loader giving up
  when the address space is used up) counts as "over the budget" only from a child that had begun.

**Two kinds of failure.** A child that ended in a way that means "this file is over the budget"
(SIGABRT, SIGSEGV, SIGBUS, SIGILL, SIGTRAP, SIGXCPU, exit 127 after the marker, a `MemoryError`) is
a `REFUSED` outcome with the reason `TOO_COMPLEX`: final, the caller never tries that file again.
Anything that says nothing about the file (no or a malformed reply, SIGKILL -- the OOM killer, so
memory pressure on the host --, any other signal, the timeout, a failure to start) raises
`ShrinkChildError`: the caller records the shrink as failed.

**The protocol.** stdin: one JSON line (`memory_mb`, `cpu_seconds`, and `force` when the caller
wants a WebP whatever it saves) and then the file's bytes.
stdout: `#started`, then one JSON line `{"outcome": "shrunk" | "kept" | "refused" | "error",
"length": N, ...}` and `N` raw bytes (the WebP of a `shrunk` outcome, none otherwise). The reply is
untrusted -- it comes from a process that has just decoded a hostile file -- so the parent checks
every field, the length and the WebP's magic bytes.

This file is run as a script by the child, so it imports only the standard library at module
level and loads the engine by its path there; in a process with the app loaded it imports it
normally (so a test that changes one of the engine's constants changes what runs here). With
`IMAGE_SHRINK_SANDBOX` off (pytest) `shrink_in_child` just calls the engine in-process.
"""

import json
import logging
import os
import signal
import subprocess
import sys
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .image_shrink import Outcome

logger = logging.getLogger(__name__)


class ShrinkChildError(Exception):
    """The child ended in a way that says nothing about the file (see the module docstring)."""


# -- The engine -----------------------------------------------------------------------------------


def _engine():
    """The engine module: imported normally with the app loaded, else (the child) by its path."""
    import importlib

    if __package__:
        return importlib.import_module('.image_shrink', __package__)
    found = sys.modules.get('image_shrink_engine')
    if found is not None:
        return found
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        'image_shrink_engine', Path(__file__).resolve().with_name('image_shrink.py')
    )
    if spec is None or spec.loader is None:
        raise ImportError('image_shrink.py could not be found.')
    module = importlib.util.module_from_spec(spec)
    sys.modules['image_shrink_engine'] = module
    spec.loader.exec_module(module)
    return module


# -- The parent -----------------------------------------------------------------------------------

_CHILD_ENV_KEYS = ('PATH', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH', 'SYSTEMROOT')
_STARTED_MARKER = b'#started\n'
#: How the OS ends a child that is over the budget (not SIGKILL: see the module docstring).
_BUDGET_SIGNALS = frozenset(
    {
        signal.SIGABRT,
        signal.SIGSEGV,
        signal.SIGBUS,
        signal.SIGXCPU,
        signal.SIGILL,
        signal.SIGTRAP,
    }
)
#: Exit statuses that mean the same, but only from a child that had started.
_BUDGET_EXIT_STATUSES = frozenset({127})
#: After the CPU limit (SIGXCPU) the kernel sends SIGKILL this many seconds later.
_CPU_GRACE_SECONDS = 2
#: The most a reply's width or height may claim (a sanity bound on an untrusted number).
_MAX_DIMENSION = 100_000

_warned_missing_user = False


def _unprivileged_ids(user: str) -> dict:
    """`subprocess` arguments that run the child as `user` with no supplementary groups, when this
    process is root and `user` exists; `{}` (the child keeps our identity) otherwise."""
    global _warned_missing_user
    if not user or not hasattr(os, 'geteuid') or os.geteuid() != 0:
        return {}
    import pwd

    try:
        entry = pwd.getpwnam(user)
    except KeyError:
        if not _warned_missing_user:
            _warned_missing_user = True
            logger.warning(
                'IMAGE_SHRINK_CHILD_USER %r does not exist; the image child runs as root', user
            )
        return {}
    return {'user': entry.pw_uid, 'group': entry.pw_gid, 'extra_groups': []}


def _describe_exit(returncode: int) -> str:
    """How a child ended, for the log: a signal's name or the exit status."""
    if returncode < 0:
        try:
            return f'signal {signal.Signals(-returncode).name}'
        except ValueError:
            return f'signal {-returncode}'
    return f'exit status {returncode}'


def shrink_in_child(data: bytes, *, force: bool = False) -> 'Outcome':
    """`image_shrink.shrink_image(data, force=force)`, in a child process under a resource budget
    (the settings `IMAGE_SHRINK_*`), or in this process when `IMAGE_SHRINK_SANDBOX` is off.

    Raises:
        ShrinkChildError: the child failed in a way that says nothing about the file.
    """
    from django.conf import settings

    if not settings.IMAGE_SHRINK_SANDBOX:
        return _run_engine(_engine(), data, force)
    options: dict[str, Any] = {'force': True} if force else {}
    return run_child(
        data,
        memory_mb=settings.IMAGE_SHRINK_MEMORY_MB,
        cpu_seconds=settings.IMAGE_SHRINK_CPU_SECONDS,
        timeout=settings.IMAGE_SHRINK_TIMEOUT_SECONDS,
        child_user=settings.IMAGE_SHRINK_CHILD_USER,
        **options,
    )


def _run_engine(engine, data: bytes, force: bool) -> 'Outcome':
    return engine.shrink_image(data, force=True) if force else engine.shrink_image(data)


def run_child(
    data: bytes,
    *,
    memory_mb: int,
    cpu_seconds: float,
    timeout: float,
    child_user: str = '',
    command: list[str] | None = None,
    force: bool = False,
) -> 'Outcome':
    """Run the child and read its answer; see the module docstring. `command` replaces the child's
    command line (tests only)."""
    engine = _engine()
    command = command or [sys.executable, '-I', str(Path(__file__).resolve())]
    # Only what the interpreter and its libraries need: no keys, tokens or database credentials in
    # a process that decodes files strangers sent.
    env = {key: os.environ[key] for key in _CHILD_ENV_KEYS if key in os.environ}
    request: dict = {'memory_mb': memory_mb, 'cpu_seconds': cpu_seconds}
    if force:
        request['force'] = True
    payload = json.dumps(request).encode() + b'\n' + data

    def run(identity: dict) -> subprocess.CompletedProcess:
        # On a timeout `run` kills the child and waits for it before raising. Its own session keeps
        # a terminal's signals (Ctrl-C on a local worker) from reaching it; `RLIMIT_CPU` still ends
        # one whose worker is gone. Its stderr is dropped: it is unbounded and can echo the file.
        return subprocess.run(
            command,
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=env,
            check=False,
            start_new_session=True,
            **identity,
        )

    try:
        identity = _unprivileged_ids(child_user)
        try:
            result = run(identity)
        except PermissionError:
            if not identity:
                raise
            # Not allowed to switch user (no CAP_SETUID), or that user can't run the interpreter:
            # better a child with the worker's own identity than every shrink failing to start.
            logger.warning(
                "Could not start the image child as %r; running it as the worker's user",
                child_user,
            )
            result = run({})
    except subprocess.TimeoutExpired as exc:
        logger.error('Shrinking an image took more than %s s; child killed', timeout)
        raise ShrinkChildError('Shrinking the image took too long.') from exc
    except OSError as exc:  # could not even start it
        logger.error('Could not start the image child: %s', type(exc).__name__)
        raise ShrinkChildError('Shrinking the image could not be started.') from exc

    started = result.stdout.startswith(_STARTED_MARKER)
    stdout = result.stdout[len(_STARTED_MARKER) :] if started else result.stdout
    if result.returncode != 0:
        description = _describe_exit(result.returncode)
        if (result.returncode < 0 and -result.returncode in _BUDGET_SIGNALS) or (
            started and result.returncode in _BUDGET_EXIT_STATUSES
        ):
            logger.warning(
                'The child shrinking an image (%d bytes) ended with %s: over its budget '
                '(%d MB, %s CPU s)',
                len(data),
                description,
                memory_mb,
                cpu_seconds,
            )
            return engine.Outcome(engine.REFUSED, len(data), reason=engine.TOO_COMPLEX)
        logger.error(
            'The child shrinking an image (%d bytes) ended with %s and no usable answer',
            len(data),
            description,
        )
        raise ShrinkChildError('Shrinking the image failed.')
    return _outcome_from(stdout, len(data), engine)


def _fail(message: str) -> ShrinkChildError:
    logger.error('The image child sent an unusable answer: %s', message)
    return ShrinkChildError('Shrinking the image failed.')


def _is_int(value: object) -> bool:
    return type(value) is int


def _outcome_from(stdout: bytes, from_bytes: int, engine) -> 'Outcome':
    """The `Outcome` of the child's reply, checking every part of it (it is untrusted)."""
    header, newline, body = stdout.partition(b'\n')
    if not newline:
        raise _fail('no header line')
    try:
        reply = json.loads(header)
    except ValueError:
        raise _fail('the header is not JSON') from None
    if not isinstance(reply, dict):
        raise _fail('the header is not an object')
    length = reply.get('length')
    if not _is_int(length) or length != len(body):
        raise _fail('the length does not match the data')
    kind = reply.get('outcome')
    if kind == 'shrunk':
        width, height = reply.get('width'), reply.get('height')
        if not (
            _is_int(width)
            and _is_int(height)
            and 0 < width <= _MAX_DIMENSION
            and 0 < height <= _MAX_DIMENSION
        ):
            raise _fail('bad dimensions')
        if length == 0 or body[:4] != b'RIFF' or body[8:12] != b'WEBP':
            raise _fail('the data is not a WebP')
        return engine.Outcome(
            engine.SHRUNK,
            from_bytes,
            data=body,
            content_type=engine.WEBP,
            width=width,
            height=height,
        )
    if length != 0:
        raise _fail('unexpected data')
    if kind == 'kept':
        return engine.Outcome(engine.KEPT, from_bytes)
    if kind == 'refused':
        reason = reply.get('reason')
        if reason not in engine.REASONS:
            raise _fail('unknown reason')
        return engine.Outcome(engine.REFUSED, from_bytes, reason=reason)
    if kind == 'error' and reply.get('kind') == 'too_complex':
        return engine.Outcome(engine.REFUSED, from_bytes, reason=engine.TOO_COMPLEX)
    if kind == 'error' and reply.get('kind') == 'failed':
        raise _fail('the child reported a failure')
    raise _fail('unknown outcome')


# -- The child ------------------------------------------------------------------------------------

_OOM_SCORE_ADJ_PATH = '/proc/self/oom_score_adj'


def _prefer_to_be_oom_killed(path: str = _OOM_SCORE_ADJ_PATH) -> None:
    """In the child: make the kernel's OOM killer pick this process before the worker. Raising
    one's own score needs no privilege; not Linux, nothing to do."""
    try:
        with open(path, 'w') as score:
            score.write('1000')
    except OSError:
        pass


def _limit_resources(memory_mb: int, cpu_seconds: float) -> None:
    """In the child: cap the address space (Linux; elsewhere `RLIMIT_AS` isn't enforced and macOS
    rejects it), the CPU time (the soft limit ends the child with SIGXCPU; it also ends a child
    orphaned by a killed worker) and core dumps."""
    import resource

    cpu = max(1, int(cpu_seconds))
    limits = [
        (resource.RLIMIT_CPU, (cpu, cpu + _CPU_GRACE_SECONDS)),
        (resource.RLIMIT_CORE, (0, 0)),
    ]
    if sys.platform.startswith('linux'):
        limit = memory_mb * 1024 * 1024
        limits.append((resource.RLIMIT_AS, (limit, limit)))
    for which, value in limits:
        try:
            resource.setrlimit(which, value)
        except ValueError, OSError:
            pass


def _frame(header: dict, body: bytes = b'') -> bytes:
    return json.dumps({**header, 'length': len(body)}).encode() + b'\n' + body


def _frame_for(outcome) -> bytes:
    if outcome.state == 'shrunk':
        return _frame(
            {'outcome': 'shrunk', 'width': outcome.width, 'height': outcome.height}, outcome.data
        )
    if outcome.state == 'kept':
        return _frame({'outcome': 'kept'})
    return _frame({'outcome': 'refused', 'reason': outcome.reason})


def _child_main() -> None:
    _prefer_to_be_oom_killed()
    # Libraries log and warn about the file; the parent drops stderr anyway, this keeps the child
    # from spending time on it.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter('ignore')
    # Keep anything a library prints to stdout out of the reply.
    reply_stream = os.fdopen(os.dup(1), 'wb')
    os.dup2(2, 1)
    try:
        request = json.loads(sys.stdin.buffer.readline())
        _limit_resources(request['memory_mb'], request['cpu_seconds'])
        reply_stream.write(_STARTED_MARKER)
        reply_stream.flush()
        data = sys.stdin.buffer.read()
        out = _frame_for(_run_engine(_engine(), data, request.get('force') is True))
    except MemoryError:
        out = _frame({'outcome': 'error', 'kind': 'too_complex'})
    except Exception:  # a broken request or installation: nothing to do with the file
        out = _frame({'outcome': 'error', 'kind': 'failed'})
    reply_stream.write(out)
    reply_stream.flush()


if __name__ == '__main__':
    _child_main()
