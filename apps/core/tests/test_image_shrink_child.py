"""The sandboxed child of the image engine (issue #403): `apps.core.services.image_shrink_child`.
How each way a child can end is mapped (with stand-in commands), that its untrusted reply is
checked strictly, and a real child end to end."""

import ast
import io
import json
import pathlib
import signal
import sys

import pytest
from PIL import Image

from apps.core import image_shrink_checks
from apps.core.services import image_shrink, image_shrink_child
from apps.core.services.image_shrink import KEPT, REFUSED, SHRUNK
from apps.core.services.image_shrink_child import ShrinkChildError, run_child, shrink_in_child

pytestmark = pytest.mark.unit

STARTED = b'#started\n'


def noise(width: int, height: int) -> Image.Image:
    grey = Image.effect_noise((width, height), 90)
    return Image.merge('RGB', (grey, grey.transpose(Image.Transpose.ROTATE_180), grey))


def encode(image: Image.Image, fmt: str) -> bytes:
    out = io.BytesIO()
    image.save(out, fmt)
    return out.getvalue()


WEBP = encode(noise(16, 16), 'WEBP')


def frame(header: dict, body: bytes = b'', *, length: object = None) -> bytes:
    header = {**header, 'length': len(body) if length is None else length}
    return json.dumps(header).encode() + b'\n' + body


def printing(reply: bytes, *, started: bool = True) -> list[str]:
    """A stand-in child that writes `reply` to stdout and exits 0."""
    data = (STARTED if started else b'') + reply
    return [sys.executable, '-c', f'import sys; sys.stdout.buffer.write({data!r})']


def dying(code: str, *, started: bool = True) -> list[str]:
    """A stand-in child that runs `code` after (optionally) saying it started."""
    marker = f'sys.stdout.buffer.write({STARTED!r}); sys.stdout.flush();' if started else ''
    return [sys.executable, '-c', f'import os, signal, sys; {marker} {code}']


def run(command: list[str], data: bytes = b'abc', **kwargs):
    return run_child(
        data,
        memory_mb=1024,
        cpu_seconds=20,
        timeout=kwargs.pop('timeout', 20),
        command=command,
        **kwargs,
    )


class TestTheWaysAChildEnds:
    def test_a_shrunk_reply(self):
        reply = frame({'outcome': 'shrunk', 'width': 16, 'height': 16}, WEBP)

        outcome = run(printing(reply), b'x' * 100)

        assert outcome.state == SHRUNK
        assert outcome.data == WEBP
        assert outcome.content_type == 'image/webp'
        assert (outcome.width, outcome.height, outcome.from_bytes) == (16, 16, 100)

    def test_a_kept_reply(self):
        outcome = run(printing(frame({'outcome': 'kept'})), b'x' * 100)

        assert (outcome.state, outcome.from_bytes) == (KEPT, 100)

    @pytest.mark.parametrize('reason', sorted(image_shrink.REASONS))
    def test_a_refused_reply_for_every_reason(self, reason):
        outcome = run(printing(frame({'outcome': 'refused', 'reason': reason})))

        assert (outcome.state, outcome.reason) == (REFUSED, reason)

    def test_a_too_complex_error_reply_is_a_refusal(self):
        outcome = run(printing(frame({'outcome': 'error', 'kind': 'too_complex'})))

        assert (outcome.state, outcome.reason) == (REFUSED, image_shrink.TOO_COMPLEX)

    @pytest.mark.parametrize(
        'name',
        ['SIGABRT', 'SIGSEGV', 'SIGBUS', 'SIGILL', 'SIGTRAP'],
    )
    def test_a_native_crash_means_over_the_budget(self, name):
        if not hasattr(signal, name):
            pytest.skip(name)
        outcome = run(dying(f'os.kill(os.getpid(), signal.{name})'))

        assert (outcome.state, outcome.reason) == (REFUSED, image_shrink.TOO_COMPLEX)

    def test_the_cpu_limit_means_over_the_budget(self):
        outcome = run(dying('os.kill(os.getpid(), signal.SIGXCPU)'))

        assert outcome.reason == image_shrink.TOO_COMPLEX

    def test_exit_127_after_it_started_means_over_the_budget(self):
        outcome = run(dying('os._exit(127)'))

        assert outcome.reason == image_shrink.TOO_COMPLEX

    def test_exit_127_before_it_started_is_a_broken_install(self):
        with pytest.raises(ShrinkChildError):
            run(dying('os._exit(127)', started=False))

    def test_sigkill_is_the_oom_killer_and_says_nothing_about_the_file(self):
        with pytest.raises(ShrinkChildError):
            run(dying('os.kill(os.getpid(), signal.SIGKILL)'))

    def test_another_signal_says_nothing_about_the_file(self):
        with pytest.raises(ShrinkChildError):
            run(dying('os.kill(os.getpid(), signal.SIGTERM)'))

    def test_an_ordinary_failure_exit_says_nothing_about_the_file(self):
        with pytest.raises(ShrinkChildError):
            run(dying('sys.exit(1)'))

    def test_the_child_reporting_a_failure(self):
        with pytest.raises(ShrinkChildError):
            run(printing(frame({'outcome': 'error', 'kind': 'failed'})))

    def test_a_child_that_takes_too_long_is_killed(self):
        with pytest.raises(ShrinkChildError):
            run(dying('import time; time.sleep(30)'), timeout=0.5)

    def test_a_child_that_cannot_start(self):
        with pytest.raises(ShrinkChildError):
            run(['/no/such/interpreter'])

    def test_no_reply_at_all(self):
        with pytest.raises(ShrinkChildError):
            run(printing(b''))


class TestTheReplyIsUntrusted:
    @pytest.mark.parametrize(
        'reply',
        [
            pytest.param(b'not json at all', id='no newline'),
            pytest.param(b'not json\n', id='not json'),
            pytest.param(b'[1, 2]\n', id='not an object'),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 1, 'height': 1}, WEBP[:-1], length=len(WEBP)),
                id='truncated',
            ),
            pytest.param(
                frame(
                    {'outcome': 'shrunk', 'width': 1, 'height': 1}, WEBP + b'x', length=len(WEBP)
                ),
                id='too long',
            ),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 1, 'height': 1}, WEBP, length=True),
                id='length is a bool',
            ),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 1, 'height': 1}, WEBP, length='9'),
                id='length is a string',
            ),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 0, 'height': 1}, WEBP), id='no width'
            ),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 1.5, 'height': 1}, WEBP), id='float width'
            ),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 10**9, 'height': 1}, WEBP), id='absurd width'
            ),
            pytest.param(frame({'outcome': 'shrunk', 'height': 1}, WEBP), id='missing width'),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 1, 'height': 1}, b'GIF89a' + b'x' * 20),
                id='not a WebP',
            ),
            pytest.param(
                frame({'outcome': 'shrunk', 'width': 1, 'height': 1}, b''), id='shrunk with no data'
            ),
            pytest.param(frame({'outcome': 'kept'}, b'extra'), id='kept with data'),
            pytest.param(frame({'outcome': 'refused', 'reason': 'because'}), id='unknown reason'),
            pytest.param(frame({'outcome': 'refused'}), id='no reason'),
            pytest.param(frame({'outcome': 'melted'}), id='unknown outcome'),
            pytest.param(frame({'outcome': 'error', 'kind': 'other'}), id='unknown error kind'),
        ],
    )
    def test_a_malformed_reply_is_a_failure_not_a_result(self, reply):
        with pytest.raises(ShrinkChildError):
            run(printing(reply))

    def test_the_stdout_of_a_library_does_not_get_into_the_reply(self):
        """A real child redirects fd 1 to stderr, keeping a library's print out of the frame."""
        script = (
            "import os, sys; out = os.fdopen(os.dup(1), 'wb'); os.dup2(2, 1); print('noise');"
            f'out.write({STARTED + frame({"outcome": "kept"})!r}); out.flush()'
        )

        assert run([sys.executable, '-c', script]).state == KEPT


class TestARealChild:
    @pytest.fixture(autouse=True)
    def sandbox(self, settings):
        settings.IMAGE_SHRINK_SANDBOX = True
        settings.IMAGE_SHRINK_MEMORY_MB = 2048  # a test run's address space is not the worker's
        settings.IMAGE_SHRINK_CHILD_USER = ''

    def test_a_big_image_is_shrunk(self):
        data = encode(noise(2600, 1500), 'PNG')

        outcome = shrink_in_child(data)

        assert outcome.state == SHRUNK
        assert outcome.content_type == 'image/webp'
        assert max(outcome.width, outcome.height) == 2000
        assert Image.open(io.BytesIO(outcome.data)).format == 'WEBP'
        assert outcome.from_bytes == len(data)

    def test_a_small_image_is_kept_and_a_text_is_refused(self):
        assert shrink_in_child(encode(noise(30, 20), 'PNG')).state == KEPT

        outcome = shrink_in_child(b'just some text')

        assert (outcome.state, outcome.reason) == (REFUSED, image_shrink.UNSUPPORTED)

    def test_a_damaged_image_is_unreadable(self):
        data = encode(noise(2600, 1500), 'PNG')[:3000]

        assert shrink_in_child(data).reason == image_shrink.UNREADABLE

    def test_the_child_gets_no_secrets_in_its_environment(self, monkeypatch):
        monkeypatch.setenv('SECRET_KEY', 'do-not-leak')
        seen = {}
        real = image_shrink_child.subprocess.run

        def spy(*args, **kwargs):
            seen['env'] = kwargs['env']
            seen['session'] = kwargs['start_new_session']
            seen['stderr'] = kwargs['stderr']
            return real(*args, **kwargs)

        monkeypatch.setattr(image_shrink_child.subprocess, 'run', spy)

        shrink_in_child(b'text')

        assert 'SECRET_KEY' not in seen['env']
        assert seen['session'] is True
        assert seen['stderr'] == image_shrink_child.subprocess.DEVNULL


class TestTheSandboxSwitch:
    def test_off_the_engine_runs_in_this_process(self, settings, monkeypatch):
        settings.IMAGE_SHRINK_SANDBOX = False

        def no_child(*args, **kwargs):
            raise AssertionError('a child was started')

        monkeypatch.setattr(image_shrink_child.subprocess, 'run', no_child)
        monkeypatch.setattr(
            image_shrink,
            'shrink_image',
            lambda data: image_shrink.Outcome(KEPT, len(data)),
        )

        assert shrink_in_child(b'abc').state == KEPT

    def test_on_it_uses_the_settings(self, settings, monkeypatch):
        settings.IMAGE_SHRINK_SANDBOX = True
        settings.IMAGE_SHRINK_MEMORY_MB = 700
        settings.IMAGE_SHRINK_CPU_SECONDS = 7
        settings.IMAGE_SHRINK_TIMEOUT_SECONDS = 19
        settings.IMAGE_SHRINK_CHILD_USER = 'someone'
        seen = {}

        def fake(data, **kwargs):
            seen.update(kwargs)
            return image_shrink.Outcome(KEPT, len(data))

        monkeypatch.setattr(image_shrink_child, 'run_child', fake)

        shrink_in_child(b'abc')

        assert seen == {
            'memory_mb': 700,
            'cpu_seconds': 7,
            'timeout': 19,
            'child_user': 'someone',
        }


class TestTheModule:
    def test_it_imports_only_the_standard_library_at_module_level(self):
        """The child runs it as a script under `python -I`: no Django, no relative import."""
        tree = ast.parse(pathlib.Path(image_shrink_child.__file__).read_text())
        for node in tree.body:
            if isinstance(node, ast.Import):
                assert not any(alias.name.startswith(('django', 'apps')) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0 and not (node.module or '').startswith(('django', 'apps'))

    def test_the_engine_loads_by_its_path_as_the_child_does(self):
        import subprocess

        script = (
            'import importlib.util, sys; '
            f'spec = importlib.util.spec_from_file_location("e", {image_shrink.__file__!r}); '
            'm = importlib.util.module_from_spec(spec); sys.modules["e"] = m; '
            'spec.loader.exec_module(m); '
            'print(m.shrink_image(b"not an image").reason)'
        )
        result = subprocess.run(
            [sys.executable, '-I', '-c', script], capture_output=True, text=True, check=True
        )

        assert result.stdout.strip() == 'unsupported'


class TestTheSettingsChecks:
    def ids(self, **overrides):
        return [problem.id for problem in image_shrink_checks.check_image_shrink_budget()]

    def test_the_defaults_are_fine(self, settings):
        settings.IMAGE_SHRINK_SANDBOX = True
        settings.IMAGE_SHRINK_MEMORY_MB = 1024
        settings.IMAGE_SHRINK_CPU_SECONDS = 20
        settings.IMAGE_SHRINK_TIMEOUT_SECONDS = 45

        assert self.ids() == []

    def test_a_small_memory_a_tiny_cpu_and_a_short_timeout_are_warnings(self, settings):
        settings.IMAGE_SHRINK_SANDBOX = True
        settings.IMAGE_SHRINK_MEMORY_MB = 100
        settings.IMAGE_SHRINK_CPU_SECONDS = 20
        settings.IMAGE_SHRINK_TIMEOUT_SECONDS = 21

        assert self.ids() == ['core.W022', 'core.W023']
        settings.IMAGE_SHRINK_CPU_SECONDS = 0
        assert 'core.W023' in self.ids()

    def test_off_nothing_is_checked(self, settings):
        settings.IMAGE_SHRINK_SANDBOX = False
        settings.IMAGE_SHRINK_MEMORY_MB = 0

        assert self.ids() == []
        assert image_shrink_checks.check_image_shrink_child() == []

    def test_the_self_test_warns_when_the_child_cannot_answer(self, settings, monkeypatch):
        settings.IMAGE_SHRINK_SANDBOX = True
        settings.DEBUG = False

        def broken(data):
            raise ShrinkChildError('no')

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', broken)

        assert [p.id for p in image_shrink_checks.check_image_shrink_child()] == ['core.W024']

    def test_the_self_test_passes_with_a_working_child(self, settings):
        settings.IMAGE_SHRINK_SANDBOX = True
        settings.IMAGE_SHRINK_CHILD_USER = ''
        settings.DEBUG = False

        assert image_shrink_checks.check_image_shrink_child() == []


@pytest.mark.parametrize('sandbox', [False, True])
def test_force_always_makes_a_webp(settings, sandbox):
    """A caller whose file must become a WebP (a HEIC, issue #407) gets one even when the file is
    small and the result no smaller."""
    settings.IMAGE_SHRINK_SANDBOX = sandbox
    data = encode(Image.new('RGB', (8, 8), 'red'), 'PNG')

    assert shrink_in_child(data).state == KEPT
    forced = shrink_in_child(data, force=True)

    assert forced.state == SHRUNK and forced.content_type == 'image/webp'
    assert (forced.width, forced.height) == (8, 8)


def test_force_does_not_override_a_refusal(settings):
    settings.IMAGE_SHRINK_SANDBOX = False
    out = io.BytesIO()
    frames = [Image.new('RGB', (20, 20), color) for color in ('red', 'blue')]
    frames[0].save(out, 'WEBP', save_all=True, append_images=frames[1:])

    assert shrink_in_child(out.getvalue(), force=True).state == REFUSED
