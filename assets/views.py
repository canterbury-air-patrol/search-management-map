"""
Views for assets
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.decorators import method_decorator
from django.views import View

from organization.decorators import asset_is_operator, asset_is_recorder
from organization.models import Organization, OrganizationAsset
from smm.api_helpers import request_data
from tokens.helpers import (
    asset_list_forbidden_response,
    restrict_assets_to_token_scope,
    token_auth_allowed,
    token_forbidden_response,
)
from .api_permissions import (
    asset_catalog_forbidden_response,
    create_catalog_entry,
    required_catalog_name,
    reserve_creation,
)
from .models import AssetType, Asset, AssetCreation, AssetStatusValue, AssetStatus


def _asset_ids(data):
    """Accept integer IDs and decimal form values, including the _id aliases."""
    ids = {}
    for field in ('organization', 'asset_type', 'owner'):
        value = data.get(field)
        if value in (None, ''):
            value = data.get(f'{field}_id')
        if value in (None, ''):
            ids[field] = None
            continue
        if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2 ** 63:
            return None, f'Invalid {field} ID'
        ids[field] = value
    return ids, None


def _asset_create_context(request, data):
    """Resolve the requested records after validating form or JSON input."""
    ids, error = _asset_ids(data)
    if error is not None:
        return None, JsonResponse({'error': error}, status=400)

    organization = None
    if ids['organization'] is not None:
        organization = get_object_or_404(Organization, pk=ids['organization'], deleted__isnull=True)
    forbidden = asset_catalog_forbidden_response(request, organization=organization)
    if forbidden is not None:
        return None, forbidden

    name, error = required_catalog_name(data, Asset)
    if error is not None:
        return None, JsonResponse({'error': error}, status=400)
    if ids['asset_type'] is None:
        return None, JsonResponse({'error': 'asset_type is required'}, status=400)
    asset_type = get_object_or_404(AssetType, pk=ids['asset_type'])
    owner = request.user
    if ids['owner'] is not None:
        owner = get_object_or_404(get_user_model(), pk=ids['owner'])
        if owner != request.user and not request.user.is_superuser:
            return None, HttpResponseForbidden("Cannot create assets for another owner")

    return {
        'name': name,
        'asset_type': asset_type,
        'owner': owner,
        'organization': organization,
    }, None


def _asset_retry(creation, owner, organization):
    """Do not return assets transferred away from the original owner or organization."""
    asset = Asset.objects.filter(pk=creation.asset_id, owner=owner).first()
    if asset is None or (organization is not None and not OrganizationAsset.objects.filter(
            asset=asset, organization=organization, removed__isnull=True).exists()):
        return JsonResponse({'error': 'The original asset is no longer available'}, status=410)
    return JsonResponse(asset.as_object(status=None))


def _create_asset(request, *, name, asset_type, owner, organization):
    """Reserve a key for the normalized request before inserting either record."""
    fields = {
        'name': name,
        'asset_type': asset_type.pk,
        'owner': owner.pk,
        'organization': organization.pk if organization is not None else None,
    }
    creation, retry, error = reserve_creation(request, fields, AssetCreation)
    if error is not None:
        return error
    if retry:
        return _asset_retry(creation, owner, organization)

    asset = Asset.objects.create(name=name, asset_type=asset_type, owner=owner)
    if organization is not None:
        OrganizationAsset.objects.create(organization=organization, asset=asset, added_by=request.user)
    if creation is not None:
        creation.asset = asset
        creation.save(update_fields=['asset'])
    return JsonResponse(asset.as_object(status=None), status=201)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
class AssetStatusValuesView(View):
    """List or create asset status values."""

    http_method_names = ['get', 'post']

    def post(self, request):
        """Add a status value to the catalog."""
        return create_catalog_entry(request, AssetStatusValue)

    def get(self, request):
        """Return the available status values."""
        return JsonResponse({'values': [v.as_object() for v in AssetStatusValue.objects.all()]})


@method_decorator(login_required, name="dispatch")
@method_decorator(asset_is_operator, name="dispatch")
class AssetView(View):
    """
    View of a specific asset (pure asset data only)
    """
    def as_json(self, request, asset):
        """
        Return asset identity and status as JSON.
        """
        data = {
            'asset_id': asset.pk,
            'name': asset.name,
            'asset_type': asset.asset_type.name,
            'owner': str(asset.owner),
        }
        status = AssetStatus.current_for_asset(asset)
        if status is not None:
            data['status'] = status.as_object()
        return JsonResponse(data)

    def get(self, request, asset):
        """
        Return asset details as JSON or render the asset UI page.
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request, asset)
        return render(request, 'assets/ui.html', {'assetId': asset.pk, 'assetName': asset.name})


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
class AssetsTypeView(View):
    """
    View for all asset types
    """
    def as_json(self):
        """
        Return the asset types as a json array
        """
        asset_types = AssetType.objects.all()
        return JsonResponse({'asset_types': [at.as_object() for at in asset_types]})

    def get(self, request):
        """
        Return a list of possible asset types
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json()
        return render(request, 'assets/type_list.html', {})

    def post(self, request):
        """
        Create a new asset type.
        """
        return create_catalog_entry(request, AssetType)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
class AssetsView(View):
    """
    View for all assets this user can see
    """
    def as_json(self, request):
        """
        Return all this users assets as json
        """
        assets = restrict_assets_to_token_scope(request, Asset.objects.filter(owner=request.user))
        return JsonResponse({'assets': [a.as_object() for a in assets]})

    def get(self, request):
        """
        Show the assets this user is the owner of
        """
        forbidden = asset_list_forbidden_response(request)
        if forbidden is not None:
            return forbidden
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request)
        return render(request, 'assets/list.html', {})

    @transaction.atomic
    def post(self, request):
        """
        Create a new asset.
        """
        data, error = request_data(request)
        if error is not None:
            return JsonResponse({'error': error}, status=400)
        try:
            context, error = _asset_create_context(request, data)
        except Http404:
            return JsonResponse({'error': 'Organization, asset type or owner not found'}, status=404)
        if error is not None:
            return error
        return _create_asset(request, **context)


@method_decorator(login_required, name='dispatch')
@method_decorator(asset_is_recorder, name='post')
@method_decorator(token_auth_allowed, name='get')
class AssetStatusView(View):
    """
    Get or set the status for a given asset.
    GET is open to any authenticated user; POST requires recorder permission.
    """
    def get(self, request, asset_id):
        """Return the current status for the asset, or an empty object if none is set."""
        asset = get_object_or_404(Asset, pk=asset_id)
        forbidden = token_forbidden_response(request, asset=asset)
        if forbidden is not None:
            return forbidden
        status = AssetStatus.current_for_asset(asset)
        return JsonResponse(status.as_object()) if status else JsonResponse({})

    def post(self, request, asset):
        """Set a new status for the asset (recorder permission required)."""
        value_id = request.POST.get('value_id')
        status_value = get_object_or_404(AssetStatusValue, pk=value_id)
        notes = request.POST.get('notes')
        status = AssetStatus.objects.create(status=status_value, asset=asset, notes=notes)
        return JsonResponse(status.as_object())
