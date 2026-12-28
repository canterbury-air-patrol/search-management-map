"""
Views for self-service API token management.
"""

import hashlib
import json
from datetime import UTC, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import connection, transaction
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from assets.models import Asset
from mission.models import Mission
from organization.models import Organization

from .helpers import get_api_token, token_auth_allowed
from .lifecycle import revoke
from .models import (
    TokenEvent,
    APIToken,
    TokenCreation,
    SCOPE_ALLOWED_RESOURCES,
    SCOPE_CHOICES,
    SCOPE_REQUIRED_RESOURCES,
)


VALID_SCOPE_TYPES = {scope_type for scope_type, _label in SCOPE_CHOICES}
RESOURCE_MODELS = {
    'asset_id': Asset,
    'mission_id': Mission,
    'organization_id': Organization,
}
# The model's scope rules, keyed by the form field names used here. The
# database constraints enforce the same rules.
SCOPE_ALLOWED_RESOURCE_FIELDS = {
    scope_type: frozenset(f'{field}_id' for field in fields)
    for scope_type, fields in SCOPE_ALLOWED_RESOURCES.items()
}
SCOPE_REQUIRED_RESOURCE_FIELDS = {
    scope_type: frozenset(f'{field}_id' for field in fields)
    for scope_type, fields in SCOPE_REQUIRED_RESOURCES.items()
}


def _token_summary(token):
    """
    Return the API token metadata that can be shown after creation.
    """
    return {
        'id': token.pk,
        'prefix': token.prefix,
        'name': token.name,
        'description': token.description,
        'scope_type': token.scope_type,
        'organization_id': token.organization_id,
        'mission_id': token.mission_id,
        'asset_id': token.asset_id,
        'can_read': token.can_read,
        'can_write': token.can_write,
        'can_admin': token.can_admin,
        'created': token.created.isoformat(),
        'expires': token.expires.isoformat() if token.expires else None,
        'last_used': token.last_used.isoformat() if token.last_used else None,
        'revoked': token.revoked,
    }


def _parse_permissions(post):
    """Default only omitted flags and reject ambiguous permission values."""
    permissions = {}
    for field, default in (('can_read', 'true'), ('can_write', 'false'), ('can_admin', 'false')):
        value = post.get(field, default).lower()
        if value in ('1', 'true', 'yes', 'on'):
            permissions[field] = True
        elif value in ('0', 'false', 'no', 'off'):
            permissions[field] = False
        else:
            return None, _bad_request(f'{field} must be a boolean')
    if permissions['can_admin'] and not permissions['can_write']:
        return None, _bad_request('can_admin requires can_write')
    return permissions, None


def _parse_id(value, model_class):
    """Reject invalid and out-of-range primary keys before an ORM lookup."""
    try:
        pk = int(value)
    except (TypeError, ValueError):
        return None
    minimum, maximum = connection.ops.integer_field_range(model_class._meta.pk.get_internal_type())
    return pk if minimum <= pk <= maximum else None


def _bad_request(message):
    """
    Return a JSON 400 response with a validation message.
    """
    return JsonResponse({'error': message}, status=400)


def _parse_resource_id(post_data, field_name, model_class):
    """
    Return a validated foreign key id from token creation input.
    """
    value = post_data.get(field_name)
    if value in (None, ''):
        return None, None

    resource_id = _parse_id(value, model_class)
    if resource_id is None:
        return None, _bad_request(f'{field_name} must be a valid id')

    # Hold the resource through insertion so it cannot disappear after validation.
    resources = model_class.objects.select_for_update().filter(pk=resource_id)
    if model_class is Organization:
        resources = resources.filter(deleted__isnull=True)
    if not resources.exists():
        return None, _bad_request(f'{field_name} does not exist')

    return resource_id, None


def _parse_expires(value):
    """
    Return a future expiry datetime from token creation input.
    """
    if not value:
        return None, None

    try:
        expires = parse_datetime(value)
    except ValueError:
        expires = None
    if expires is None:
        return None, _bad_request('expires must be an ISO 8601 datetime')

    if timezone.is_naive(expires):
        expires = timezone.make_aware(expires, timezone.get_current_timezone())

    now = timezone.now()
    if settings.TOKEN_MAX_DAYS and expires > now + timedelta(days=settings.TOKEN_MAX_DAYS):
        return None, _bad_request("expires exceeds the maximum token lifetime")
    if expires <= now:
        return None, _bad_request('expires must be in the future')

    return expires, None


def _validate_scope_resources(scope_type, resource_ids):
    """
    Return a 400 response if scope/resource fields are inconsistent.
    """
    if not scope_type:
        return _bad_request('scope_type is required')
    if scope_type not in VALID_SCOPE_TYPES:
        return _bad_request('scope_type is not valid')

    allowed_fields = SCOPE_ALLOWED_RESOURCE_FIELDS[scope_type]
    for field_name, resource_id in resource_ids.items():
        if resource_id is not None and field_name not in allowed_fields:
            return _bad_request(f'{field_name} is not valid for {scope_type} scope')

    for field_name in SCOPE_REQUIRED_RESOURCE_FIELDS.get(scope_type, ()):
        if resource_ids[field_name] is None:
            return _bad_request(f'{field_name} is required for {scope_type} scope')

    return None


def _parse_token_labels(post):
    """Validate the user-facing name and optional description."""
    name = post.get('name', '').strip()
    max_length = APIToken._meta.get_field('name').max_length
    if not 1 <= len(name) <= max_length:
        return None, _bad_request(f'name must be between 1 and {max_length} characters')

    description = post.get('description', '').strip()
    limit = APIToken._meta.get_field('description').max_length
    if len(description) > limit or '\x00' in description:
        return None, _bad_request(f'description must be at most {limit} characters without null bytes')

    return {'name': name, 'description': description}, None


def _validated_token_data(post):
    """
    Return validated token creation fields or a 400 response.
    """
    labels, error = _parse_token_labels(post)
    if error is not None:
        return None, error

    scope_type = post.get('scope_type')
    resource_ids = {}
    for field_name, model_class in RESOURCE_MODELS.items():
        resource_ids[field_name], error = _parse_resource_id(post, field_name, model_class)
        if error is not None:
            return None, error

    error = _validate_scope_resources(scope_type, resource_ids)
    if error is not None:
        return None, error

    expires, error = _parse_expires(post.get('expires'))
    if error is not None:
        return None, error

    permissions, error = _parse_permissions(post)
    if error is not None:
        return None, error

    return {
        **labels,
        'scope_type': scope_type,
        'organization_id': resource_ids['organization_id'],
        'mission_id': resource_ids['mission_id'],
        'asset_id': resource_ids['asset_id'],
        'expires': expires,
        **permissions,
    }, None


def _lock_owner_tokens(owner):
    """
    Serialize issuance with account-wide revocation until the transaction ends.

    Locking token rows is not enough: revocation cannot see an uncommitted one.
    Take this lock before any other. It does not block foreign key references
    to the user, so unrelated writes can continue.
    """
    get_user_model().objects.select_for_update(no_key=True).only('pk').get(pk=owner.pk)


@transaction.atomic
def _create_token(request, original=None):
    """Commit the optional retry reservation and its new credential together."""
    retry_key = request.headers.get('Idempotency-Key')
    if retry_key is not None and (not retry_key.strip() or len(retry_key) > 255):
        return _bad_request('Invalid Idempotency-Key')

    _lock_owner_tokens(request.user)
    post = request.POST
    if original:
        if not retry_key:
            return _bad_request('Rotation requires an Idempotency-Key')
        post = _rotation_fields(original, post.get('expires'))
    token_data, error = _validated_token_data(post)
    if error is not None:
        return error

    creation = None
    if retry_key is not None:
        # The unique owner/key pair serializes concurrent requests. Hash only
        # validated fields so CSRF tokens and form field order do not matter.
        fingerprint = token_data.copy()
        # Preserve issuance reservations from before descriptions existed.
        if not fingerprint['description']:
            del fingerprint['description']
        if original:
            fingerprint = {'rotates': original.pk, 'expires': None}
        if token_data['expires'] is not None:
            fingerprint['expires'] = token_data['expires'].astimezone(UTC).isoformat()
        payload = json.dumps(fingerprint, sort_keys=True)
        request_hash = hashlib.sha256(payload.encode()).hexdigest()
        creation, reserved = TokenCreation.objects.get_or_create(
            owner=request.user,
            key_hash=hashlib.sha256(retry_key.encode()).hexdigest(),
            defaults={'request_hash': request_hash},
        )
        if not reserved:
            return _retry_response(creation, request_hash)

    return _issue(request.user, token_data, creation, original)


def _issue(owner, token_data, creation, original):
    """Deliver a secret only for a new credential."""
    # Only compute relative defaults after reserving a stable retry fingerprint.
    days = settings.TOKEN_DEFAULT_DAYS or settings.TOKEN_MAX_DAYS
    if token_data["expires"] is None and days:
        token_data["expires"] = timezone.now() + timedelta(days=days)
    raw, prefix, key = APIToken.generate()
    token = APIToken.objects.create(key=key, prefix=prefix, owner=owner, **token_data)
    TokenEvent.record(token, owner, 'created', scope=token.scope_type, name=token.name,
                      mission_id=token.mission_id, organization_id=token.organization_id, asset_id=token.asset_id,
                      expires=token.expires.isoformat() if token.expires else None,
                      read=token.can_read, write=token.can_write, admin=token.can_admin)
    if original:
        TokenEvent.record(original, owner, 'rotated', replacement_id=token.pk)
    if creation is not None:
        creation.token = token
        creation.save(update_fields=['token'])
    data = _token_summary(token)
    data['token'] = raw
    return JsonResponse(data, status=201)


def _retry_response(creation, request_hash):
    """Only the initial response can disclose the raw secret."""
    if creation.request_hash != request_hash:
        return JsonResponse({'error': 'Idempotency-Key already used for another request'}, status=409)
    token = APIToken.objects.filter(pk=creation.token_id, owner_id=creation.owner_id).first()
    if token is None:
        return JsonResponse({'error': 'The original token is no longer available'}, status=410)
    return JsonResponse(_token_summary(token))


@method_decorator(login_required, name="dispatch")
@method_decorator(never_cache, name="dispatch")
class SessionTokenView(View):
    """Require session authentication for managing the owner's credentials."""

    http_method_names = ['get', 'post']

    def dispatch(self, request, *args, **kwargs):
        """Prevent API tokens from authorizing token management."""
        if get_api_token(request) is not None:
            return HttpResponseForbidden("Token management requires session authentication")
        return super().dispatch(request, *args, **kwargs)


class TokenListView(SessionTokenView):
    """List or create API tokens for the current session user."""

    def get(self, request):
        """Return metadata without credential secrets."""
        tokens = APIToken.objects.filter(owner=request.user).order_by('-created')
        return JsonResponse({'tokens': [_token_summary(token) for token in tokens]})

    def post(self, request):
        """Issue a new credential."""
        return _create_token(request)


@method_decorator(require_POST, name="dispatch")
class TokenRevokeView(SessionTokenView):
    """Revoke a single credential."""

    def post(self, request, token_id):
        """Only revoke tokens owned by the current user."""
        token_id = _parse_id(token_id, APIToken)
        if token_id is None:
            return HttpResponseForbidden()

        tokens = APIToken.objects.filter(pk=token_id, owner=request.user)
        if not tokens.exists():
            return HttpResponseForbidden()
        revoke(tokens, request.user)
        return JsonResponse({'status': 'revoked'})


class TokenRevokeAllView(SessionTokenView):
    """Preview or explicitly confirm account-wide revocation."""

    def get(self, request):
        """Show how many tokens will be revoked."""
        tokens = APIToken.objects.filter(owner=request.user, revoked=False)
        return JsonResponse({
            'count': tokens.count(),
            'warning': 'All connected devices and feeds using these tokens will lose access.',
        })

    def post(self, request):
        """Revoke the owner's remaining tokens after confirmation."""
        tokens = APIToken.objects.filter(owner=request.user, revoked=False)
        if request.POST.get('confirm') != 'yes':
            return _bad_request('Confirm revocation with confirm=yes')
        with transaction.atomic():
            _lock_owner_tokens(request.user)
            count = revoke(tokens, request.user)
        return JsonResponse({'revoked': count})


@method_decorator(require_GET, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(never_cache, name="dispatch")
@method_decorator(ensure_csrf_cookie, name="dispatch")
class TokenSettingsView(View):
    """Session settings for token management."""

    def get(self, request):
        """Offer familiar resources while still allowing an authorized operator to type an ID."""
        choices = {
            'mission': sorted({(m.pk, m.mission_name) for m in Mission.all_user_missions(request.user)}),
            'asset': list(Asset.objects.filter(owner=request.user).values_list('id', 'name')),
            'organization': list(Organization.objects.filter(deleted__isnull=True).values_list('id', 'name')),
        }
        return render(request, 'tokens/settings.html', {'choices': choices})


def _rotation_fields(original, expires):
    """Only expiry may differ from the source configuration."""
    return {
        'name': original.name, 'description': original.description, 'scope_type': original.scope_type, 'expires': expires,
        'mission_id': original.mission_id, 'asset_id': original.asset_id, 'organization_id': original.organization_id,
        'can_read': str(original.can_read), 'can_write': str(original.can_write), 'can_admin': str(original.can_admin),
    }


@method_decorator(transaction.atomic, name="dispatch")
class TokenRotateView(SessionTokenView):
    """Preview or issue a replacement. Retire the source separately after cutover."""

    def _original(self, request, token_id):
        token_id = _parse_id(token_id, APIToken)
        _lock_owner_tokens(request.user)
        return APIToken.objects.select_for_update().filter(pk=token_id, owner=request.user, revoked=False).first()

    def get(self, request, token_id):
        """Propose an expiry based on the source lifetime."""
        original = self._original(request, token_id)
        if not original:
            return HttpResponseForbidden()
        days = settings.TOKEN_DEFAULT_DAYS or settings.TOKEN_MAX_DAYS
        lifetime = timedelta(days=days) if days else None
        if original.expires:
            previous = original.expires - original.created
            if previous > timedelta(0):
                lifetime = min(previous, lifetime) if lifetime else previous
        return JsonResponse({'expires': (timezone.now() + lifetime).isoformat() if lifetime else None})

    def post(self, request, token_id):
        """Issue a replacement with the confirmed expiry."""
        original = self._original(request, token_id)
        if not original:
            return HttpResponseForbidden()
        if request.POST.get('confirm') != 'yes':
            return _bad_request('Confirm rotation with confirm=yes')
        if 'expires' not in request.POST:
            return _bad_request('Confirm the proposed expiry, using an empty value for the server default')
        return _create_token(request, original)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(require_GET, name="dispatch")
@method_decorator(never_cache, name="dispatch")
class TokenInfoView(View):
    """Details of the calling API token."""

    def get(self, request):
        """Allow a device to inspect its own grant, including a write-only grant."""
        token = get_api_token(request)
        if token is None:
            response = JsonResponse({'error': 'A token header is required'}, status=401)
            response['WWW-Authenticate'] = 'Bearer'
            return response
        return JsonResponse({
            'scope_type': token.scope_type,
            'organization_id': token.organization_id,
            'mission_id': token.mission_id,
            'asset_id': token.asset_id,
            'can_read': token.can_read,
            'can_write': token.can_write,
            'can_admin': token.can_admin,
            'expires': token.expires.isoformat() if token.expires else None,
        })
