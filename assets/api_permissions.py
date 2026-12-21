"""Permissions and creation for shared asset catalogs."""

import hashlib
import json

from django.db import transaction
from django.http import HttpResponseForbidden, JsonResponse

from organization.models import OrganizationMember
from tokens.helpers import get_api_token, token_allows_write
from tokens.models import (
    SCOPE_ALL_ASSETS,
    SCOPE_ALL_ORGANIZATIONS,
    SCOPE_GLOBAL,
    SCOPE_ORGANIZATION,
)

from .models import AssetStatusValue, AssetType, AssetTypeCreation


ASSET_ADMIN_WRITE_SCOPES = (
    SCOPE_GLOBAL,
    SCOPE_ALL_ORGANIZATIONS,
    SCOPE_ORGANIZATION,
    SCOPE_ALL_ASSETS,
)


def user_can_manage_asset_catalog(user, organization=None, *, lock=False):
    """
    Return whether the user can create asset catalog records.
    """
    if user.is_superuser:
        return True

    memberships = OrganizationMember.objects.filter(
        user=user,
        role='A',
        removed__isnull=True,
        organization__deleted__isnull=True,
    )
    if organization is not None:
        memberships = memberships.filter(organization=organization)
    if lock:
        # Hold the authorizing membership through the asset and link inserts.
        return memberships.select_for_update(of=('self',)).only('pk').first() is not None
    return memberships.exists()


def _token_allows_asset_catalog_write(request, organization=None):
    """
    Return whether the request token permits asset catalog writes.
    """
    token = get_api_token(request)
    if token is None:
        return True

    if token.scope_type not in ASSET_ADMIN_WRITE_SCOPES:
        return False

    if token.scope_type == SCOPE_ORGANIZATION or token.organization_id is not None:
        return organization is not None and token.organization_id == organization.pk

    return True


def asset_catalog_forbidden_response(request, organization=None):
    """
    Return 403 if a request cannot create asset catalog records.
    """
    token = get_api_token(request)
    if token is not None and not token_allows_write(request):
        return HttpResponseForbidden()

    if not _token_allows_asset_catalog_write(request, organization=organization):
        return HttpResponseForbidden()

    if not user_can_manage_asset_catalog(request.user, organization=organization, lock=True):
        return HttpResponseForbidden()

    return None


CATALOG_WRITE_SCOPES = (SCOPE_GLOBAL, SCOPE_ALL_ORGANIZATIONS, SCOPE_ALL_ASSETS)


def can_create_catalog_entry(request):
    """Shared catalogs have no resource to match an organization restriction."""
    token = get_api_token(request)
    if not token_allows_write(request):
        return False
    if token is not None and (token.scope_type not in CATALOG_WRITE_SCOPES or token.organization_id is not None):
        return False

    return user_can_manage_asset_catalog(request.user)


def catalog_data(request):
    """Keep parser exceptions out of client-facing validation messages."""
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body)
        except (ValueError, RecursionError):
            return None, 'Invalid JSON'
        if not isinstance(data, dict):
            return None, 'Expected a JSON object'
        return data, None
    return request.POST, None


def required_catalog_name(data, model):
    """Validate the name against the destination model before writing."""
    name = data.get('name')
    if not isinstance(name, str) or not name.strip():
        return None, 'name is required'
    name = name.strip()
    limit = model._meta.get_field('name').max_length
    if len(name) > limit or '\x00' in name:
        return None, f'name must be at most {limit} characters and contain no null bytes'
    if any('\ud800' <= char <= '\udfff' for char in name):
        return None, 'Invalid name'
    return name, None


def _catalog_fields(request, model):
    """Validate form and JSON inputs before writing to the catalog."""
    data, error = catalog_data(request)
    if error is not None:
        return None, error

    name, error = required_catalog_name(data, model)
    if error is not None:
        return None, error

    description = data.get('description')
    if description is not None and (not isinstance(description, str) or '\x00' in description):
        return None, 'description must be text without null bytes'
    fields = {'name': name, 'description': description or (None if model._meta.get_field('description').null else '')}
    if model is AssetStatusValue:
        inop = str(data.get('inop', False)).lower()
        if inop not in ('1', 'true', 'yes', 'on', '0', 'false', 'no', 'off', ''):
            return None, 'inop must be a boolean'
        fields['inop'] = inop in ('1', 'true', 'yes', 'on')
    return fields, None


def reserve_creation(request, fields, model):
    """Reserve a per-user key in the caller's transaction or identify a retry."""
    key = request.headers.get('Idempotency-Key')
    if key is None:
        return None, False, None
    if not key.strip() or len(key) > 255:
        return None, False, JsonResponse({'error': 'Invalid Idempotency-Key'}, status=400)

    payload = json.dumps(fields, sort_keys=True)
    request_hash = hashlib.sha256(payload.encode()).hexdigest()
    creation, reserved = model.objects.get_or_create(
        owner=request.user,
        key_hash=hashlib.sha256(key.encode()).hexdigest(),
        defaults={'request_hash': request_hash},
    )
    if creation.request_hash != request_hash:
        return None, False, JsonResponse({'error': 'Idempotency-Key already used for another request'}, status=409)
    return creation, not reserved, None


@transaction.atomic
def _create_asset_type(request, fields):
    """Reserve the key and create the type in one transaction across both URLs."""
    creation, retry, error = reserve_creation(request, fields, AssetTypeCreation)
    if error is not None:
        return error
    if retry:
        entry = AssetType.objects.filter(pk=creation.asset_type_id).first()
        if entry is None:
            return JsonResponse({'error': 'The original asset type is no longer available'}, status=410)
        return JsonResponse(entry.as_object())

    entry = AssetType.objects.create(**fields)
    if creation is not None:
        creation.asset_type = entry
        creation.save(update_fields=['asset_type'])
    return JsonResponse(entry.as_object(), status=201)


def create_catalog_entry(request, model):
    """Create a catalog entry without overwriting a status on concurrent retries."""
    if not can_create_catalog_entry(request):
        return HttpResponseForbidden()
    fields, error = _catalog_fields(request, model)
    if error is not None:
        return JsonResponse({'error': error}, status=400)

    if model is AssetType:
        return _create_asset_type(request, fields)
    entry, created = model.objects.get_or_create(name=fields.pop('name'), defaults=fields)
    if not created:
        return JsonResponse({'error': 'name already exists'}, status=409)
    return JsonResponse(entry.as_object(), status=201)
