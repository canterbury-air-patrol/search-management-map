"""Email owners of API tokens approaching expiry."""

from datetime import timedelta
from smtplib import SMTPException

from django.contrib.auth import get_user_model
from django.core.mail import get_connection, send_mail
from django.core.mail.backends.smtp import EmailBackend as SMTPBackend
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from organization.models import Organization
from tokens.models import APIToken, TokenEvent


class DeliveryError(Exception):
    """A mail failure safe to report without the recipient or server response."""


def _deliver(message, recipient):
    connection = get_connection()
    if isinstance(connection, SMTPBackend):
        if connection.timeout is None:
            connection.timeout = 10
        if not isinstance(connection.timeout, (float, int)) or not 0 < connection.timeout < float('inf'):
            raise CommandError('EMAIL_TIMEOUT must be a positive finite number')
    try:
        if not send_mail('Search Management Map token expiry', message, None, [recipient], connection=connection):
            raise SMTPException('Delivery failed')
    except (OSError, ValueError) as exc:
        raise DeliveryError(type(exc).__name__) from exc


@transaction.atomic
def notify(token_id, days):
    """Serialize senders and recheck the credential after acquiring its lock."""
    # Match rotation and bulk revocation's owner-first lock order.
    owner = get_user_model().objects.select_for_update(of=('self',), no_key=True).filter(api_tokens__pk=token_id).first()
    if not owner or not owner.is_active or not owner.email:
        return False
    token = APIToken.objects.select_for_update().filter(pk=token_id, owner=owner, revoked=False, expires__isnull=False).first()
    if not token:
        return False
    if token.organization_id is not None and not Organization.objects.select_for_update(no_key=True).filter(pk=token.organization_id, deleted__isnull=True).exists():
        return False
    now = timezone.now()
    if not now < token.expires <= now + timedelta(days=days):
        return False
    details = {'expires': token.expires.isoformat(), 'days': days}
    if TokenEvent.objects.filter(token_id=token.pk, action='reminded', details=details).exists():
        return False
    message = (f'Your API token {token.name} ({token.prefix}) expires at {token.expires.isoformat()}. '
               'Open API tokens in Search Management Map to rotate it before expiry.')
    _deliver(message, owner.email)
    TokenEvent.record(token, None, 'reminded', **details)
    return True


class Command(BaseCommand):
    """Run from a daily scheduler with a fixed reminder window."""

    help = 'Email active owners once per token expiry and reminder window.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=7)

    def handle(self, *args, **options):
        days = options['days']
        if not 1 <= days <= 36500:
            raise CommandError('Choose 1 to 36500 days')
        now = timezone.now()
        pending = APIToken.objects.filter(revoked=False, expires__gt=now, expires__lte=now + timedelta(days=days))
        sent = failed = 0
        for token_id in pending.values_list('pk', flat=True).iterator():
            try:
                sent += int(notify(token_id, days))
            except DeliveryError as exc:
                self.stderr.write(f'Token {token_id} reminder failed ({exc})')
                failed += 1
        self.stdout.write(f'Sent {sent} reminders')
        if failed:
            raise CommandError(f'{failed} deliveries failed. Run again to retry.')
