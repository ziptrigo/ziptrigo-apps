import uuid
from datetime import datetime
from typing import ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models.functions import Lower

from apps.accounts.models import User

from ..limits import CONTACT_EMAIL_MAX, CONTACT_NAME_MAX


class W9Contact(models.Model):
    """Someone in accounting the user sends W-9s to (issue #360, phase 4): a name and an email,
    kept in the user's own order. The dialog that sends W-9s offers them as checkboxes.

    The email is stored with its domain lower-cased (the local part as typed) and is unique per
    user ignoring case. There is no link from a share to a contact: a share keeps the addresses it
    was emailed to (`W9ShareRecipient`), so changing or deleting a contact later changes nothing
    about a link already sent."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_contacts'
        ),
    )
    user_id: UUID
    name = cast(str, models.CharField(max_length=CONTACT_NAME_MAX))
    email = cast(str, models.EmailField(max_length=CONTACT_EMAIL_MAX))
    position = cast(int, models.PositiveIntegerField(default=0, db_default=0))
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        verbose_name = 'accounting contact'
        ordering = ['position', 'created_at', 'pk']
        constraints = [
            models.UniqueConstraint(Lower('email'), 'user', name='w9_contact_email_user'),
        ]

    def __str__(self) -> str:
        return f'{self.name} <{self.email}>'
