"""Remove inactive credentials only after an explicit retention period."""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from tokens.models import APIToken, TokenEvent


BATCH_SIZE = 500


@transaction.atomic
def _delete_batch(candidates):
    """Commit each batch with its audit events and release its row locks."""
    rows = list(candidates.select_for_update().values_list('pk', 'owner_id')[:BATCH_SIZE])
    if not rows:
        return 0, None
    APIToken.objects.filter(pk__in=[pk for pk, _ in rows]).delete()
    TokenEvent.objects.bulk_create([
        TokenEvent(token_id=pk, owner_id=owner_id, action='cleaned') for pk, owner_id in rows
    ])
    return len(rows), rows[-1][0]


class Command(BaseCommand):
    """Keep retry reservations and audit records independent of token removal."""

    help = 'Preview token cleanup. Pass --apply to delete the matching records.'

    def add_arguments(self, parser):
        parser.allow_abbrev = False
        parser.add_argument('--days', type=int, required=True)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        days = options['days']
        if not 1 <= days <= 36500:
            raise CommandError('Choose 1 to 36500 retention days')
        cutoff = timezone.now() - timedelta(days=days)
        candidates = APIToken.objects.filter(
            Q(revoked=True, revoked_at__lt=cutoff) | Q(revoked=False, expires__lt=cutoff)
        ).order_by('pk')
        if not options['apply']:
            self.stdout.write(f'Would delete {candidates.count()} tokens retired before {cutoff}')
            return
        deleted = 0
        remaining = candidates
        while True:
            count, last_pk = _delete_batch(remaining)
            deleted += count
            if count < BATCH_SIZE:
                break
            remaining = candidates.filter(pk__gt=last_pk)
        self.stdout.write(f'Deleted {deleted} tokens')
