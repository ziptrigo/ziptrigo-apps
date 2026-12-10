"""In-memory fake of the bucket behind the images of notes: no network, deterministic.

It is the To-do tests' fake (the same subset of `S3Storage`), under a name of its own so the
browser tests can build on it."""

from apps.todo.tests.fakes import FakeTodoStorage, b64_sha256

__all__ = ['FakeNotesStorage', 'b64_sha256']


class FakeNotesStorage(FakeTodoStorage):
    pass
