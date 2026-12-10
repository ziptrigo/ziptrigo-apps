"""No stored image of a note says where it was taken (issue #407): every upload has its location
and camera data removed when it completes, shrunk or not."""

import json

import pytest
from botocore.exceptions import ClientError
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.core.tests.metadata_images import (
    XMP,
    exif,
    frames,
    gps_of,
    heic_with_gps,
    jpeg_with_gps,
    leaks,
    picture,
    png_with_gps,
    save,
    webp_with_gps,
)

from ..models import Note, NoteImage
from ..services import (
    create_note,
    delete_forever,
    duplicate,
    duplicate_shared,
    images,
    shrinking,
    storage,
    trash,
)
from .api_support import auth, post  # noqa: F401 -- `auth` is a fixture
from .factories import make_link, make_note
from .images_support import (
    account_of,
    add_image,
    b64_sha256,
    reference,
    small_png,
    start,
    stored_bytes,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

SAMPLES = {
    'jpeg': (jpeg_with_gps, 'photo.jpg'),
    'png': (png_with_gps, 'shot.png'),
    'webp': (webp_with_gps, 'pic.webp'),
    'heic': (heic_with_gps, 'IMG_1.heic'),
}


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title='Plan')


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Run a block's on-commit work (the upload with its metadata is deleted there)."""

    def run():
        return django_capture_on_commit_callbacks(execute=True)

    return run


def stored(image: NoteImage, fake_storage) -> bytes:
    return fake_storage.objects[image.object_key]


def clean_everywhere(fake_storage) -> None:
    """Nothing in the bucket says where anything was taken."""
    for key, data in fake_storage.objects.items():
        assert leaks(data) == [], key


@pytest.mark.parametrize('kind', SAMPLES)
def test_the_stored_file_has_no_location(note, fake_storage, commit, kind):
    make, filename = SAMPLES[kind]
    data = make()
    assert leaks(data)

    with commit():
        image = add_image(note, data, filename=filename, shrink=False)

    kept = stored(image, fake_storage)
    assert leaks(kept) == [] and gps_of(kept) == {}
    assert frames(kept) == frames(data)  # the same picture, the same way up
    # The upload itself is gone, and everything the row says is about the clean file.
    assert set(fake_storage.objects) == {image.object_key}
    assert image.object_key.startswith(f'{storage.image_key(note.user_id, image.pk)}.c')
    assert image.size_bytes == len(kept)
    assert image.sha256 == b64_sha256(kept)
    assert stored_bytes(note.user) == len(kept)


def test_the_size_of_a_turned_photo_is_still_read(note):
    image = add_image(note, jpeg_with_gps(6))

    assert (image.width, image.height) == (64, 96)


def test_an_image_without_metadata_stays_where_it_was_uploaded(note, fake_storage):
    data = small_png()

    image = add_image(note, data)

    assert image.file_key == '' and stored(image, fake_storage) == data


@pytest.mark.auto_shrink
@pytest.mark.parametrize('kind', ['jpeg', 'heic'])
def test_the_kept_original_of_a_shrunk_image_is_clean_too(note, fake_storage, commit, kind):
    if kind == 'jpeg':  # big enough to be shrunk
        data = save('JPEG', picture(2400, 300), quality=95, exif=exif(), xmp=XMP)
    else:  # a HEIC is converted whatever its size
        data = heic_with_gps()
    assert leaks(data)

    with commit():
        image = add_image(note, data, filename=SAMPLES[kind][1], shrink=True)
    image.refresh_from_db()

    assert image.shrink['state'] == 'shrunk'
    original = fake_storage.objects[image.kept_file_key]
    assert leaks(original) == [] and gps_of(original) == {}
    assert stored_bytes(note.user) == len(original) + image.size_bytes
    clean_everywhere(fake_storage)


def test_a_heic_waiting_to_be_converted_hands_no_location_to_a_visitor(
    note, funded_user, other_user, fake_storage, commit
):
    theirs = make_note(other_user, title='Shared')
    with commit():
        image = add_image(theirs, heic_with_gps(), filename='IMG_1.heic')
    Note.objects.filter(pk=theirs.pk).update(content=reference(image))
    NoteImage.objects.filter(pk=image.pk).update(**shrinking.pending_fields())
    link = make_link(theirs)

    with commit():
        copy = duplicate_shared(link, funded_user)

    assert NoteImage.objects.filter(note=copy).count() == 1
    clean_everywhere(fake_storage)


@pytest.mark.parametrize('state', ['failed', 'refused'])
def test_a_heic_that_was_not_converted_is_clean(note, fake_storage, commit, state):
    with commit():
        image = add_image(note, heic_with_gps(), filename='IMG_1.heic')
    NoteImage.objects.filter(pk=image.pk).update(shrink={'state': state})
    Note.objects.filter(pk=note.pk).update(content=reference(image))
    note.refresh_from_db()

    with commit():
        duplicate(note, note.user)

    assert NoteImage.objects.count() == 2
    clean_everywhere(fake_storage)


def test_a_file_that_cannot_be_cleaned_is_refused(note, fake_storage):
    ticket = start(note, jpeg_with_gps()[:120], filename='cut.jpg')

    with pytest.raises(ValidationError) as caught:
        images.complete_upload(ticket.image)

    assert caught.value.messages == [
        "This image couldn't be read well enough to remove its location and camera data, so it "
        "wasn't added. Save it again (as a JPEG or PNG, say) and try once more."
    ]
    assert not NoteImage.objects.exists() and fake_storage.objects == {}
    assert stored_bytes(note.user) == 0


def test_a_clean_file_that_cannot_be_written_leaves_the_upload_to_try_again(
    note, fake_storage, monkeypatch, commit
):
    data = jpeg_with_gps()
    ticket = start(note, data)

    def broken(*args, **kwargs):
        raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'PutObject')

    with monkeypatch.context() as patch:
        patch.setattr(fake_storage, 'put_object', broken)
        with pytest.raises(ValidationError) as caught:
            images.complete_upload(ticket.image)

    assert caught.value.messages == ['The image could not be saved; try again.']
    row = NoteImage.objects.get()
    assert not row.uploaded and row.file_key == '' and stored_bytes(note.user) == 0

    with commit():
        image = images.complete_upload(row)

    assert image.uploaded and leaks(stored(image, fake_storage)) == []
    assert set(fake_storage.objects) == {image.object_key}


def test_completing_again_with_a_stale_row_answers_the_finished_image(note, fake_storage, commit):
    ticket = start(note, jpeg_with_gps())
    stale = NoteImage.objects.get(pk=ticket.image.pk)
    with commit():
        first = images.complete_upload(ticket.image)

    # The upload is gone by now: the second call must not call that a failure.
    again = images.complete_upload(stale)

    assert again.uploaded and again.object_key == first.object_key
    assert stored_bytes(note.user) == first.size_bytes
    assert set(fake_storage.objects) == {first.object_key}


def test_two_completions_at_once_keep_one_clean_file(note, fake_storage, monkeypatch, commit):
    ticket = start(note, jpeg_with_gps())
    other_call = NoteImage.objects.get(pk=ticket.image.pk)
    real = fake_storage.put_object
    winners = []

    def the_other_call_finishes_first(key, body, **kwargs):
        real(key, body, **kwargs)
        if not winners:
            winners.append(None)
            winners[0] = images.complete_upload(other_call)

    monkeypatch.setattr(fake_storage, 'put_object', the_other_call_finishes_first)

    with commit():
        image = images.complete_upload(ticket.image)

    assert image.object_key == winners[0].object_key
    assert set(fake_storage.objects) == {image.object_key}
    assert stored_bytes(note.user) == image.size_bytes


def test_a_refusal_after_the_clean_file_was_written_removes_both(note, fake_storage):
    ticket = start(note, jpeg_with_gps())
    account = account_of(note.user)
    account.frozen_at = timezone.now()
    account.save(update_fields=['frozen_at'])

    with pytest.raises(ValidationError):
        images.complete_upload(ticket.image)

    assert fake_storage.objects == {} and not NoteImage.objects.exists()


@pytest.mark.parametrize('way', ['image', 'note'])
def test_deleting_removes_an_upload_put_back_after_it_finished(note, fake_storage, commit, way):
    data = jpeg_with_gps()
    with commit():
        image = add_image(note, data)
    upload_key = storage.image_key(note.user_id, image.pk)
    fake_storage.seed(upload_key, data)  # its PUT URL outlives the completion

    with commit():
        if way == 'image':
            images.delete_image(image)
        else:
            trash(note)
            note.refresh_from_db()
            delete_forever(note)

    assert fake_storage.objects == {}


def test_the_editors_upload_is_cleaned(web, note, fake_storage, commit):
    data = jpeg_with_gps()
    body = {
        'name': 'a.jpg',
        'size': len(data),
        'checksum_sha256': b64_sha256(data),
        'shrink': False,
    }
    ticket = web.post(
        reverse('notes:image-start', args=[note.pk]), json.dumps(body), 'application/json'
    ).json()
    fake_storage.seed(storage.image_key(note.user_id, ticket['image_id']), data)

    with commit():
        done = web.post(reverse('notes:image-complete', args=[note.pk, ticket['image_id']]))

    assert done.status_code == 200
    assert done.json()['size_bytes'] < len(data)
    clean_everywhere(fake_storage)


def test_the_apis_upload_is_cleaned(client, auth, note, fake_storage, commit):  # noqa: F811
    data = jpeg_with_gps()
    body = {'filename': 'a.jpg', 'size': len(data), 'checksum_sha256': b64_sha256(data)}
    ticket = post(client, f'/notes/{note.pk}/images', auth, body).json()
    fake_storage.seed(storage.image_key(note.user_id, ticket['image_id']), data)

    with commit():
        done = post(client, f'/notes/{note.pk}/images/{ticket["image_id"]}/complete', auth)

    assert done.status_code == 200, done.content
    assert done.json()['size_bytes'] == len(next(iter(fake_storage.objects.values())))
    clean_everywhere(fake_storage)
