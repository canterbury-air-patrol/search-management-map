"""Transactional operations shared by account and staff token management."""

from django.db import transaction
from django.utils import timezone

from .models import TokenEvent


@transaction.atomic
def revoke(tokens, actor):
    """Record each transition once, even when two actions overlap."""
    # Admin changelists join the owner. Locking that row after the token
    # would invert the owner-first lock order used by account-wide revocation.
    rows = list(tokens.filter(revoked=False).order_by('pk').select_for_update(of=('self',)).only('pk', 'owner_id'))
    now = timezone.now()
    tokens.filter(pk__in=[row.pk for row in rows]).update(revoked=True, revoked_at=now)
    TokenEvent.objects.bulk_create([
        TokenEvent(token_id=row.pk, owner_id=row.owner_id, actor_id=actor.pk, action='revoked')
        for row in rows
    ])
    return len(rows)
