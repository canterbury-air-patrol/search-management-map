"""Inspect expired and revoked credentials without printing secrets."""

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from tokens.models import APIToken


class Command(BaseCommand):
    """List candidate metadata for all owners or a selected owner."""

    help = 'List expired and revoked tokens grouped by owner ID.'

    def add_arguments(self, parser):
        parser.add_argument('--owner', type=int)

    def handle(self, *args, **options):
        rows = APIToken.objects.filter(Q(revoked=True) | Q(expires__lte=timezone.now()))
        if options['owner'] is not None:
            rows = rows.filter(owner_id=options['owner'])
        count = 0
        for token in rows.order_by('owner_id', Coalesce('revoked_at', 'expires'), 'pk').defer('key').iterator():
            count += 1
            self.stdout.write(f'owner={token.owner_id} id={token.pk} prefix={token.prefix} '
                              f'revoked={token.revoked} revoked_at={token.revoked_at} expires={token.expires}')
        self.stdout.write(f'Total: {count}')
