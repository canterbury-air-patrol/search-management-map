"""
Helpers for enforcing API token permissions and resource scope.
"""

from django.http import HttpResponseForbidden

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


def check_token_scope(request, *, organization=None, mission=None, asset=None):
    # pylint: disable=too-many-return-statements,too-many-branches
    """
    Return whether the request token permits the given resource scope.

    Session-authenticated requests have no API token, so existing decorators
    keep controlling access and this helper returns True.
    """
    token = get_api_token(request)
    if token is None:
        return True

    scope = token.scope_type

    if scope == SCOPE_GLOBAL:
        return True

    if scope == SCOPE_ALL_ORGANIZATIONS:
        return True

    if scope == SCOPE_ORGANIZATION:
        if organization is None:
            return True
        return token.organization_id == organization.pk

    if scope == SCOPE_ALL_MISSIONS:
        if token.organization_id and organization:
            return token.organization_id == organization.pk
        return True

    if scope == SCOPE_MISSION:
        if mission is None:
            return True
        return token.mission_id == mission.pk

    if scope == SCOPE_ALL_ASSETS:
        if token.organization_id and organization:
            return token.organization_id == organization.pk
        return True

    if scope == SCOPE_ASSET:
        if asset is None:
            return True
        return token.asset_id == asset.pk

    return False


def token_request_requires_write(request):
    """
    Return whether this request method should require token write permission.
    """
    return request.method not in SAFE_METHODS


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
    """
    if not check_token_scope(request, organization=organization, mission=mission, asset=asset):
        return HttpResponseForbidden()
    if admin and not token_allows_admin(request):
        return HttpResponseForbidden()
    if write and not token_allows_write(request):
        return HttpResponseForbidden()
    return None
