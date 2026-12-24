"""Attribute direct and cascading token deletions to the initiating admin."""

from contextvars import ContextVar

from django.db.models.signals import pre_delete
from django.dispatch import receiver

from .models import APIToken, TokenEvent


_admin_request = ContextVar('token_admin_request', default=None)


def admin_delete_audit(get_response):
    """Django's deletion collector has no request and bypasses child ModelAdmins."""
    def middleware(request):
        if request.method != 'POST':
            return get_response(request)
        context = _admin_request.set(request)
        try:
            return get_response(request)
        finally:
            _admin_request.reset(context)

    return middleware


@receiver(pre_delete, sender=APIToken)
def record_admin_deletion(instance, using, **kwargs):
    """Record only rows still present inside the collector's transaction."""
    request = _admin_request.get()
    if not request or not request.resolver_match or 'admin' not in request.resolver_match.app_names:
        return

    # A concurrent delete may have won since collection. Lock only the
    # token, never the owner joined by the admin changelist.
    if APIToken.objects.using(using).select_for_update().filter(pk=instance.pk).exists():
        TokenEvent.record(instance, request.user, 'deleted')
