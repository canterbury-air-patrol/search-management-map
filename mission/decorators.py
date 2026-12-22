"""
Function decorators to make dealing with missions easier
"""

from contextlib import nullcontext
from functools import wraps

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.http import HttpResponseForbidden, Http404
from django.core.exceptions import ObjectDoesNotExist
from django.contrib.auth import get_user_model

from organization.decorators import user_can_operate_asset
from organization.models import OrganizationMember
from tokens.helpers import (
    mission_asset_status_forbidden_response,
    token_auth_allowed,
    token_forbidden_response,
    token_request_requires_write,
)

from .models import Mission, MissionUser, MissionAsset, MissionOrganization


def mission_user_get(mission_id, user):
    """
    Get the mission_user for the given mission id and user.
    """
    mission = get_object_or_404(Mission, pk=mission_id)
    # Find any direct membership first
    try:
        return MissionUser.objects.get(mission=mission, user=user)
    except ObjectDoesNotExist:
        mission_organizations = MissionOrganization.objects.filter(
            mission=mission, removed__isnull=True, organization__deleted__isnull=True,
        ).select_related('organization')

        # Fetch all OrganizationMember entries for the user in these organizations
        organization_ids = mission_organizations.values_list('organization_id', flat=True)
        organization_members = OrganizationMember.objects.filter(
            organization_id__in=organization_ids, user=user, removed__isnull=True
        )

        if organization_members.exists():
            add_orgs = False
            add_users = False

            for mission_org in mission_organizations:
                if mission_org.permissions_organization_add:
                    add_orgs = True
                if mission_org.permissions_user_add:
                    add_users = True
                if add_orgs and add_users:
                    break

            return MissionUser(
                mission=mission,
                user=user,
                permissions_organization_add=add_orgs,
                permissions_user_add=add_users,
            )
    raise Http404("Not Found")


def mission_is_member_no_variable(view_func):
    """
    Make sure that user is a member of the mission
    """
    @wraps(view_func)
    def wrapper_is_member(*args, **kwargs):
        mission_user = mission_user_get(kwargs['mission_id'], args[0].user)
        kwargs.pop('mission_id')
        forbidden = token_forbidden_response(
            args[0],
            mission=mission_user.mission,
            write=token_request_requires_write(args[0]),
        )
        if forbidden is not None:
            return forbidden
        return view_func(*args, **kwargs)
    return token_auth_allowed(wrapper_is_member)


def mission_is_member(view_func):
    """
    Make sure that user is a member of the mission
    """
    @wraps(view_func)
    def wrapper_is_member(*args, **kwargs):
        mission_user = mission_user_get(kwargs['mission_id'], args[0].user)
        kwargs.pop('mission_id')
        forbidden = token_forbidden_response(
            args[0],
            mission=mission_user.mission,
            write=token_request_requires_write(args[0]),
        )
        if forbidden is not None:
            return forbidden
        return view_func(*args, mission_user=mission_user, **kwargs)
    return token_auth_allowed(wrapper_is_member)


def mission_closed_response(mission):
    """
    Return a 403 response if the mission is closed, otherwise None.

    Use this inside views that serve both reads and writes (e.g. a class-based
    view's post()) so reads of a closed mission keep working while writes are
    rejected. For write-only views prefer the mission_is_member_open decorator.
    """
    if mission.is_closed():
        return HttpResponseForbidden("This mission is closed")
    return None


def mission_is_member_open(view_func):
    """
    Make sure the user is a member of the mission and the mission is not closed.

    For write-only, *function-based* mission-scoped views. Like mission_is_member
    it reads the request from the first positional argument, so it must not be
    applied to class-based view methods (where the first argument is self) -
    those should call mission_closed_response() inside their write handlers
    instead. Closed missions are read-only, so mutations are rejected with 403
    (re-opening a mission is handled separately).
    """
    @wraps(view_func)
    def wrapper_is_member_open(*args, **kwargs):
        mission_user = mission_user_get(kwargs['mission_id'], args[0].user)
        kwargs.pop('mission_id')
        closed = mission_closed_response(mission_user.mission)
        if closed is not None:
            return closed
        forbidden = token_forbidden_response(args[0], mission=mission_user.mission, write=True)
        if forbidden is not None:
            return forbidden
        return view_func(*args, mission_user=mission_user, **kwargs)
    return token_auth_allowed(wrapper_is_member_open)


def mission_open_required(view_method, *, admin=False):
    """
    Class-based-view handler decorator: reject the request with 403 if the
    (already-resolved) mission_user's mission is closed.

    Use on write handlers (post/patch/delete) of views whose dispatch already
    runs mission_is_member, so reads of a closed mission keep working while
    writes are rejected.
    """
    @wraps(view_method)
    def wrapper(self, request, *args, mission_user, **kwargs):
        closed = mission_closed_response(mission_user.mission)
        if closed is not None:
            return closed
        forbidden = token_forbidden_response(request, mission=mission_user.mission, write=True, admin=admin)
        if forbidden is not None:
            return forbidden
        return view_method(self, request, *args, mission_user=mission_user, **kwargs)
    return token_auth_allowed(wrapper)


def mission_admin_required(view_method):
    """
    Require admin permission on the token as well as the open mission checks.
    The view still checks the owner's mission role.
    """
    return mission_open_required(view_method, admin=True)


def mission_is_admin(view_func):
    """
    Make sure the user is a member and they have an admin role of the mission
    """
    @wraps(view_func)
    def wrapper_is_admin(*args, **kwargs):
        mission_user = mission_user_get(kwargs['mission_id'], args[0].user)
        kwargs.pop('mission_id')
        if mission_user.is_admin():
            forbidden = token_forbidden_response(args[0], mission=mission_user.mission, admin=True)
            if forbidden is not None:
                return forbidden
            return view_func(*args, mission_user=mission_user, **kwargs)
        return HttpResponseForbidden("You are not an admin for this Mission")
    return token_auth_allowed(wrapper_is_admin)


def mission_can_add_organization(view_func):
    """
    Make sure the user is a member and they have the ability to add an organization to the mission
    """
    def wrapper(*args, **kwargs):
        mission_user = kwargs['mission_user']
        if mission_user.can_add_organization():
            return view_func(*args, **kwargs)
        return HttpResponseForbidden("You do not have permission to add organizations to this mission")
    return wrapper


def mission_can_add_user(view_func):
    """
    Make sure the user is a member and they have the ability to add an user to the mission
    """
    def wrapper(*args, **kwargs):
        mission_user = kwargs['mission_user']
        if mission_user.can_add_user():
            return view_func(*args, **kwargs)
        return HttpResponseForbidden("You do not have permission to add users to this mission")
    return wrapper


def mission_asset_get(asset):
    """
    Get the current MissionAsset object for an asset
    """
    try:
        mission_asset = MissionAsset.objects.get(asset=asset, removed__isnull=True)
    except ObjectDoesNotExist:
        mission_asset = None
    return mission_asset


def mission_asset_get_mission(view_func):
    """
    Find the current mission for the asset and add it to the parameters
    """
    def wrapper_mission(*args, **kwargs):
        mission_asset = mission_asset_get(kwargs['asset'])
        if mission_asset is None:
            return HttpResponseForbidden("This Asset is not currently in a mission")
        return view_func(*args, mission=mission_asset.mission, **kwargs)
    return wrapper_mission


def get_user_from_id(view_func):
    """
    Convert the user_id field to a user object
    """
    def wrapper(*args, **kwargs):
        user = get_object_or_404(get_user_model(), pk=kwargs['user_id'])
        kwargs.pop('user_id')
        return view_func(*args, user=user, **kwargs)
    return wrapper


def mission_asset_status_access(view_func):
    """Require membership and check status permissions on an active assignment."""
    @wraps(view_func)
    def wrapper(request, mission_id, asset_id):
        """Keep the assignment active until both status and timeline writes commit."""
        write = request.method == 'POST'
        with transaction.atomic() if write else nullcontext():
            mission = mission_user_get(mission_id, request.user).mission
            forbidden = mission_asset_status_forbidden_response(request, mission, asset_id, write=write)
            if forbidden is not None:
                return forbidden

            assignments = MissionAsset.objects.select_related('asset', 'mission')
            if write:
                assignments = assignments.select_for_update(of=('self', 'mission'))
            assignment = get_object_or_404(assignments, mission=mission, asset_id=asset_id, removed__isnull=True)
            if write:
                if not user_can_operate_asset(request.user, assignment.asset):
                    return HttpResponseForbidden("Not Authorized to act on behalf of this asset")
                closed = mission_closed_response(assignment.mission)
                if closed is not None:
                    return closed
            return view_func(request, mission_asset=assignment)
    return token_auth_allowed(wrapper)
