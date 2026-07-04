"""Permissions and creation for shared asset catalogs."""

import json

from django.http import HttpResponseForbidden, JsonResponse

from organization.models import OrganizationMember
from tokens.helpers import get_api_token, token_allows_write
from tokens.models import SCOPE_ALL_ASSETS, SCOPE_ALL_ORGANIZATIONS, SCOPE_GLOBAL

from .models import AssetStatusValue


CATALOG_WRITE_SCOPES = (SCOPE_GLOBAL, SCOPE_ALL_ORGANIZATIONS, SCOPE_ALL_ASSETS)


def can_create_catalog_entry(request):
    """Shared catalogs have no resource to match an organization restriction."""
    token = get_api_token(request)
    if not token_allows_write(request):
        return False
    if token is not None and (token.scope_type not in CATALOG_WRITE_SCOPES or token.organization_id is not None):
        return False

    return request.user.is_superuser or OrganizationMember.objects.filter(
        user=request.user,
        role='A',
        removed__isnull=True,
    ).exists()


def _catalog_fields(request, model):
    """Validate form and JSON inputs before writing to the catalog."""
    data = request.POST
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body)
        except (ValueError, RecursionError) as exc:
            raise ValueError('Invalid JSON') from exc
        if not isinstance(data, dict):
            raise ValueError('Expected a JSON object')

    name = data.get('name')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('name is required')
    name = name.strip()
    limit = model._meta.get_field('name').max_length
    if len(name) > limit or '\x00' in name:
        raise ValueError(f'name must be at most {limit} characters and contain no null bytes')

    description = data.get('description')
    if description is not None and (not isinstance(description, str) or '\x00' in description):
        raise ValueError('description must be text without null bytes')
    fields = {'name': name, 'description': description or (None if model._meta.get_field('description').null else '')}
    if model is AssetStatusValue:
        inop = str(data.get('inop', False)).lower()
        if inop not in ('1', 'true', 'yes', 'on', '0', 'false', 'no', 'off', ''):
            raise ValueError('inop must be a boolean')
        fields['inop'] = inop in ('1', 'true', 'yes', 'on')
    return fields


def create_catalog_entry(request, model):
    """Create a catalog entry without overwriting a status on concurrent retries."""
    if not can_create_catalog_entry(request):
        return HttpResponseForbidden()
    try:
        fields = _catalog_fields(request, model)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    if model._meta.get_field('name').unique:
        entry, created = model.objects.get_or_create(name=fields.pop('name'), defaults=fields)
        if not created:
            return JsonResponse({'error': 'name already exists'}, status=409)
    else:
        entry = model.objects.create(**fields)
    return JsonResponse(entry.as_object(), status=201)
