"""
Helpers for enforcing API token permissions and resource scope.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404

from assets.models import Asset
from mission.models import MissionOrganization

from .models import (
    SCOPE_ALL_ASSETS,
    SCOPE_ALL_MISSIONS,
    SCOPE_ALL_ORGANIZATIONS,
    SCOPE_ASSET,
    SCOPE_GLOBAL,
    SCOPE_MISSION,
    SCOPE_ORGANIZATION,
)


SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')
CROSS_MISSION_READ_SCOPES = (
    SCOPE_GLOBAL,
    SCOPE_ALL_MISSIONS,
    SCOPE_ALL_ORGANIZATIONS,
)
TOKEN_AUTH_ALLOWED_ATTR = '_smm_token_auth_allowed'


def token_auth_allowed(view_func):
    """
    Mark a view or method as intentionally accepting API token auth.
    """
    setattr(view_func, TOKEN_AUTH_ALLOWED_ATTR, True)
    return view_func


def is_token_auth_allowed(view_func, method=None):
    """
    Return whether a resolved view has opted in to API token auth.
    """
    if getattr(view_func, TOKEN_AUTH_ALLOWED_ATTR, False):
        return True

    view_class = getattr(view_func, 'view_class', None)
    if view_class is None:
        return False

    if getattr(view_class.dispatch, TOKEN_AUTH_ALLOWED_ATTR, False):
        return True

    if method:
        handler = getattr(view_class, method.lower(), None)
        if getattr(handler, TOKEN_AUTH_ALLOWED_ATTR, False):
            return True

    return False


def get_api_token(request):
    """
    Return the request API token, if token middleware attached one.
    """
    return getattr(request, 'api_token', None)


def request_has_invalid_token(request):
    """
    Return whether token middleware saw an invalid token on the request.
    """
    return getattr(request, '_invalid_token', False)


def token_allows_read(request):
    """
    Return whether the request token allows read access.
    """
    token = get_api_token(request)
    return token is None or token.can_read


def token_allows_write(request):
    """
    Return whether the request token allows write access.
    """
    token = get_api_token(request)
    return token is None or token.can_write


def token_allows_admin(request):
    """
    Return whether the request token allows admin access.
    """
    token = get_api_token(request)
    return token is None or token.can_admin


def _resource_matches(resource, pk):
    """
    Return whether a resource object matches a token FK id.
    """
    return resource is not None and pk is not None and resource.pk == pk


def _mission_belongs_to_organization(mission, organization_id):
    """
    Return whether a mission is linked to an organization.
    """
    if mission is None or organization_id is None:
        return False
    return MissionOrganization.objects.filter(
        mission=mission,
        organization_id=organization_id,
        removed__isnull=True,
    ).exists()


def _active_asset_links(organization_id):
    """An unqualified all-organizations scope accepts links to any active organization."""
    from organization.models import OrganizationAsset  # pylint: disable=import-outside-toplevel
    links = OrganizationAsset.objects.filter(removed__isnull=True, organization__deleted__isnull=True)
    if organization_id is not None:
        links = links.filter(organization_id=organization_id)
    return links


def _asset_belongs_to_organization(asset, organization_id):
    """Check a specific organization without widening an absent qualifier."""
    if asset is None or organization_id is None:
        return False
    return _active_asset_links(organization_id).filter(asset=asset).exists()


def check_token_scope(request, *, organization=None, mission=None, asset=None):
    # pylint: disable=too-many-return-statements,too-many-branches
    """
    Return whether the request token permits the given resource scope.

    Session-authenticated requests have no API token, so existing decorators
    keep controlling access and this helper returns True.

    This only narrows what request.user's own membership/ownership already
    permits - it never grants access on its own, because a token's scope is
    fully user-selectable at creation time. Callers must always pair this
    (directly, or via token_forbidden_response) with a real permission check
    keyed on request.user - never treat "in scope" as sufficient
    authorization by itself.
    """
    token = get_api_token(request)
    if token is None:
        return True

    scope = token.scope_type

    if scope == SCOPE_GLOBAL:
        return True

    if scope == SCOPE_ALL_ORGANIZATIONS:
        if organization is not None:
            return True
        if mission is not None:
            return True
        if asset is not None:
            return _active_asset_links(None).filter(asset=asset).exists()
        return False

    if scope == SCOPE_ORGANIZATION:
        if _resource_matches(organization, token.organization_id):
            return True
        if _mission_belongs_to_organization(mission, token.organization_id):
            return True
        if _asset_belongs_to_organization(asset, token.organization_id):
            return True
        return False

    if scope == SCOPE_ALL_MISSIONS:
        if mission is None:
            return False
        if token.organization_id:
            return _mission_belongs_to_organization(mission, token.organization_id)
        return True

    if scope == SCOPE_MISSION:
        return _resource_matches(mission, token.mission_id)

    if scope == SCOPE_ALL_ASSETS:
        if asset is None:
            return False
        if token.organization_id:
            return _asset_belongs_to_organization(asset, token.organization_id)
        return True

    if scope == SCOPE_ASSET:
        return _resource_matches(asset, token.asset_id)

    return False


def token_request_requires_write(request):
    """
    Return whether this request method should require token write permission.
    """
    return request.method not in SAFE_METHODS


def cross_mission_token_forbidden_response(request):
    """
    Return 403 if a token cannot read cross-mission aggregate endpoints.

    Session-authenticated requests have no API token, so existing login and
    membership checks keep controlling access.
    """
    token = get_api_token(request)
    if token is None:
        return None

    if not token_allows_read(request):
        return HttpResponseForbidden()

    if token.scope_type not in CROSS_MISSION_READ_SCOPES:
        return HttpResponseForbidden()

    return None


def cross_mission_read(view):
    """Opt in to token authentication only with the aggregate read check."""
    @token_auth_allowed
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        forbidden = cross_mission_token_forbidden_response(request)
        if forbidden is not None:
            return forbidden
        return view(request, *args, **kwargs)

    return wrapper


def restrict_to_token_organization(request, queryset):
    """Narrow the owner's missions to active links for an organization-qualified token."""
    token = get_api_token(request)
    if token is None or token.organization_id is None:
        return queryset
    links = MissionOrganization.objects.filter(organization_id=token.organization_id, removed__isnull=True)
    return queryset.filter(mission_id__in=links.values('mission_id'))


def token_forbidden_response(
        request,
        *,
        organization=None,
        mission=None,
        asset=None,
        write=False,
        admin=False):
    # pylint: disable=too-many-arguments
    """
    Return 403 if the request token lacks scope or permission; otherwise None.

    Like check_token_scope, this only narrows what request.user's own
    membership/ownership already permits - it is not itself sufficient
    authorization. Every call site must also independently verify
    request.user's real access to the resource (mission_user_get,
    organization_member_get, Asset.objects.filter(owner=request.user), etc.).
    """
    if not check_token_scope(request, organization=organization, mission=mission, asset=asset):
        return HttpResponseForbidden()
    if admin and not token_allows_admin(request):
        return HttpResponseForbidden()
    if not write and not admin and not token_allows_read(request):
        return HttpResponseForbidden()
    if write and not token_allows_write(request):
        return HttpResponseForbidden()
    return None


def asset_list_forbidden_response(request):
    """Only scopes that can identify assets may enumerate the collection."""
    token = get_api_token(request)
    if token is not None and token.scope_type not in (
            SCOPE_GLOBAL, SCOPE_ALL_ORGANIZATIONS, SCOPE_ORGANIZATION, SCOPE_ALL_ASSETS, SCOPE_ASSET):
        return HttpResponseForbidden()
    return None


def restrict_assets_to_token_scope(request, queryset):
    """Intersect assets already visible to the owner with the token's active links."""
    token = get_api_token(request)
    if token is None:
        return queryset
    if token.scope_type == SCOPE_ASSET:
        return queryset.filter(pk=token.asset_id)
    if token.organization_id is None and token.scope_type != SCOPE_ALL_ORGANIZATIONS:
        return queryset

    links = _active_asset_links(token.organization_id)
    return queryset.filter(pk__in=links.values('asset_id'))


def organization_list_forbidden_response(request):
    """Asset and mission scopes cannot enumerate organizations."""
    token = get_api_token(request)
    if token is not None and token.scope_type not in (SCOPE_GLOBAL, SCOPE_ALL_ORGANIZATIONS, SCOPE_ORGANIZATION):
        return HttpResponseForbidden()
    return None


def mission_asset_status_forbidden_response(request, mission, asset_id, *, write):
    """Check scope before an assignment lookup can disclose whether the link exists."""
    token = get_api_token(request)
    if token is None:
        return None
    if token.scope_type not in (SCOPE_ASSET, SCOPE_ALL_ASSETS):
        forbidden = token_forbidden_response(request, mission=mission, write=write)
        if forbidden is not None:
            return forbidden
        # Organization writes also require an active organization link for the asset.
        if not write or token.scope_type not in (SCOPE_ORGANIZATION, SCOPE_ALL_ORGANIZATIONS):
            return None
    asset = get_object_or_404(Asset, pk=asset_id)
    return token_forbidden_response(request, asset=asset, write=write)
