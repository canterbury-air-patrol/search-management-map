"""
Mission Create/Management Views.
"""
import json

from django.contrib.gis.geos import Point
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest, JsonResponse, HttpResponseRedirect, HttpResponseForbidden, HttpResponseNotFound, HttpResponse
from django.db import transaction
from django.db.models import OuterRef, Prefetch, Q, Subquery, Exists
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from assets.api_permissions import create_catalog_entry
from assets.models import Asset, AssetStatus
from mission.helpers import get_my_assets_not_in_mission, user_can_command_asset
from organization.decorators import asset_is_operator, get_organization_from_id
from organization.models import Organization, OrganizationMember, OrganizationAsset
from timeline.models import TimeLineEntry
from timeline.helpers import can_change_timeline_entry, timeline_record_create, \
    timeline_record_external_reference_add, timeline_record_external_reference_remove, timeline_record_external_reference_update, \
    timeline_record_mission_organization_add, timeline_record_mission_organization_update, \
    timeline_record_mission_user_add, timeline_record_mission_user_update, \
    timeline_record_mission_asset_add, timeline_record_mission_asset_remove, timeline_record_mission_asset_status
from smm.api_helpers import request_data
from tokens.models import SCOPE_ALL_MISSIONS, SCOPE_GLOBAL
from tokens.helpers import cross_mission_read, get_api_token, restrict_to_token_organization, token_auth_allowed

from .models import MissionExternalReference, MissionUser, MissionAsset, MissionAssetType, MissionOrganization, MissionAssetStatus, MissionAssetStatusValue, AssetCommand
from .forms import AssetCommandForm, MissionForm, MissionUserForm, MissionAssetForm, MissionOrganizationForm
from .decorators import mission_asset_status_access
from .decorators import get_user_from_id, mission_admin_required, mission_can_add_organization, mission_can_add_user, mission_is_member, mission_is_admin, mission_open_required


def _current_statuses_for_assets(mission_asset_ids):
    if not mission_asset_ids:
        return {}

    statuses = MissionAssetStatus.objects.filter(
        mission_asset_id__in=mission_asset_ids,
    ).select_related(
        'status',
        'mission_asset__asset',
    ).order_by(
        'mission_asset_id',
        '-since',
    ).distinct('mission_asset_id')
    return {status.mission_asset_id: status for status in statuses}


def _mission_assets_json(assets):
    mission_assets = list(assets)
    current_statuses = _current_statuses_for_assets([
        mission_asset.pk for mission_asset in mission_assets
    ])
    assets_json = []
    for mission_asset in mission_assets:
        asset_data = {
            'id': mission_asset.asset.pk,
            'name': mission_asset.asset.name,
            'type_id': mission_asset.asset.asset_type.pk,
            'type_name': mission_asset.asset.asset_type.name,
            'icon_url': mission_asset.asset.icon_url(),
        }
        if asset_status := current_statuses.get(mission_asset.pk):
            asset_data['status'] = asset_status.as_object()
        assets_json.append(asset_data)

    return JsonResponse({'assets': assets_json})


def _query_param_true(request, name):
    value = request.GET.get(name)
    return isinstance(value, str) and value.lower() in {'1', 'true', 'yes'}


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionDetailsView(View):
    """
    Show the details for a mission
    """
    def as_json(self, mission_user):
        """
        Mission details, in json
        """
        latest_status_subquery = MissionAssetStatus.objects.filter(mission_asset=OuterRef('pk')).order_by('-since').values('status__name')[:1]
        latest_since_subquery = MissionAssetStatus.objects.filter(mission_asset=OuterRef('pk')).order_by('-since').values('since')[:1]
        mission_assets = (
            MissionAsset.objects.filter(mission=mission_user.mission)
            .annotate(
                status=Subquery(latest_status_subquery),
                status_since=Subquery(latest_since_subquery),
            )
            .prefetch_related(
                Prefetch(
                    'asset__assetstatus_set',
                    queryset=AssetStatus.objects.select_related('status')
                    .order_by('asset', '-since')
                    .distinct('asset'),
                    to_attr='prefetched_statuses',
                )
            )
        )
        assets_json = []
        for ma in mission_assets:
            prefetched = getattr(ma.asset, 'prefetched_statuses', [])
            asset_status = prefetched[0] if prefetched else None
            ma_json = ma.as_object(asset_status=asset_status)
            ma_json['status'] = {
                'name': getattr(ma, 'status'),
                'since': getattr(ma, 'status_since'),
            }
            assets_json.append(ma_json)

        data = {
            'mission': mission_user.mission.as_object(mission_user.is_admin()),
            'me': str(mission_user.user),
            'admin': mission_user.is_admin(),
            'can_add_organizations': mission_user.can_add_organization(),
            'can_add_users': mission_user.can_add_user(),
            'mission_organizations': [mo.as_object() for mo in MissionOrganization.objects.filter(mission=mission_user.mission)],
            'mission_assets': assets_json,
            'mission_users': [mu.as_object() for mu in MissionUser.objects.filter(mission=mission_user.mission)],
            'mission_asset_types': [mat.as_object() for mat in MissionAssetType.objects.filter(mission=mission_user.mission)],
            'external_references': [xr.as_object() for xr in MissionExternalReference.objects.filter(mission=mission_user.mission, deleted_at__isnull=True, replaced_by__isnull=True)],
        }
        return JsonResponse(data)

    def get(self, request, mission_user):
        """
        Display the details of this mission
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(mission_user)
        data = {
            'mission': mission_user.mission,
        }
        return render(request, 'mission_details.html', data)


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_admin, name="dispatch")
class MissionCloseView(View):
    """Close a mission and release its assets."""

    def post(self, request, mission_user):
        """
        Close a Mission
        """
        if mission_user.mission.closed is not None:
            return redirect(f"/mission/{mission_user.mission.pk}/details/")

        mission_user.mission.closed = timezone.now()
        mission_user.mission.closed_by = request.user
        mission_user.mission.save()

        # Tell all the assets, and free them from this mission
        assets = MissionAsset.objects.filter(mission=mission_user.mission, removed__isnull=True)
        for mission_asset in assets:
            command = AssetCommand(asset=mission_asset.asset, issued_by=mission_user.user, command='MC', reason='The Mission was Closed', mission=mission_user.mission)
            command.save()
            mission_asset.remover = request.user
            mission_asset.removed = timezone.now()
            mission_asset.save()
            timeline_record_mission_asset_remove(mission_user.mission, request.user, asset=mission_asset.asset)

        return redirect(f"/mission/{mission_user.mission.pk}/details/")


@method_decorator(login_required, name="dispatch")
@method_decorator(ensure_csrf_cookie, name="dispatch")
class MissionListView(View):
    """Mission selection page."""

    def get(self, request):
        """
        List missions this user can select from.
        """
        return render(request, 'mission_list.html')


@method_decorator(cross_mission_read, name="dispatch")
class MissionListDataView(View):
    """Direct and organization memberships for the mission selector."""

    def get(self, request):
        """
        Provide data for all the missions this user is a member of
        """
        user_missions = restrict_to_token_organization(request, MissionUser.objects.filter(user=request.user))
        organization_missions = MissionOrganization.objects.filter(
            organization_id__in=OrganizationMember.user_current(user=request.user).values('organization_id'),
            removed__isnull=True,
        ).exclude(mission_id__in=user_missions.values('mission_id')).distinct('mission')
        organization_missions = restrict_to_token_organization(request, organization_missions)
        only = request.GET.get('only')
        if only in ('active', 'closed'):
            user_missions = user_missions.filter(mission__closed__isnull=only == 'active')
            organization_missions = organization_missions.filter(mission__closed__isnull=only == 'active')

        missions = [
            user_mission.mission.as_object(user_mission.is_admin())
            for user_mission in user_missions
        ]
        missions.extend(
            organization_mission.mission.as_object(False)
            for organization_mission in organization_missions
        )
        data = {
            'missions': missions,
        }
        return JsonResponse(data)


@method_decorator(login_required, name="dispatch")
class MissionNewView(View):
    """Create a new mission."""

    def get(self, request):
        """Render the mission creation form."""
        return render(request, 'mission_create.html', {'form': MissionForm()})

    @token_auth_allowed
    def post(self, request):
        """Create a mission and its first administrator together."""
        token = get_api_token(request)
        if token is not None and (token.scope_type not in (SCOPE_GLOBAL, SCOPE_ALL_MISSIONS) or token.organization_id is not None):
            return HttpResponseForbidden()

        data, error = request_data(request)
        if error:
            return JsonResponse({'error': error}, status=400)
        as_json = token is not None or request.content_type == 'application/json'
        form = MissionForm(data)
        if not form.is_valid():
            if as_json:
                return JsonResponse({'errors': form.errors}, status=400)
            return render(request, 'mission_create.html', {'form': form})

        with transaction.atomic():
            mission = form.save(commit=False)
            mission.creator = request.user
            mission.save()
            MissionUser.objects.create(mission=mission, user=request.user, permissions_admin=True, creator=request.user)
        if as_json:
            return JsonResponse({'mission': mission.as_object(True)}, status=201)
        return redirect(f'/mission/{mission.pk}/details/')


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionTimelineView(View):
    """
    Show/update the timeline for a mission
    """
    @staticmethod
    def can_change_entry(mission_user, entry):
        """
        Return whether the mission user can change a manual timeline entry.
        """
        return can_change_timeline_entry(mission_user, entry)

    @staticmethod
    def _timeline_order_fields(request):
        """
        Return database order fields for the requested timeline sort order.
        """
        order = request.GET.get('order', 'desc')
        if order == 'asc':
            return ('timestamp', 'pk')
        if order == 'desc':
            return ('-timestamp', '-pk')
        return None

    @staticmethod
    def _parse_timeline_datetime(value):
        """
        Parse a timeline filter datetime from the request query.
        """
        if not value:
            return None
        timestamp = parse_datetime(value)
        if timestamp is None:
            return False
        if timezone.is_naive(timestamp):
            return timezone.make_aware(timestamp, timezone.get_current_timezone())
        return timestamp

    @staticmethod
    def _timeline_action_codes(action_filter):
        """
        Match an action filter against timeline event codes and labels.
        """
        action_filter = action_filter.lower()
        return [
            code
            for code, label in TimeLineEntry.EVENT_TYPE
            if action_filter in code.lower() or action_filter in label.lower()
        ]

    def _timeline_entries(self, request, mission):
        """
        Return filtered timeline entries for the mission.
        """
        timeline_entries = TimeLineEntry.objects.filter(mission=mission)

        start = self._parse_timeline_datetime(request.GET.get('start'))
        end = self._parse_timeline_datetime(request.GET.get('end'))
        if start is False or end is False:
            return None
        if start:
            timeline_entries = timeline_entries.filter(timestamp__gte=start)
        if end:
            timeline_entries = timeline_entries.filter(timestamp__lte=end)

        user_filter = request.GET.get('user', '').strip()
        if user_filter:
            timeline_entries = timeline_entries.filter(user__username__icontains=user_filter)

        action_filter = request.GET.get('action', '').strip()
        if action_filter:
            timeline_entries = timeline_entries.filter(event_type__in=self._timeline_action_codes(action_filter))

        text_filter = request.GET.get('q', '').strip()
        if text_filter:
            timeline_entries = timeline_entries.filter(Q(message__icontains=text_filter) | Q(url__icontains=text_filter))

        return timeline_entries

    def as_json(self, request, mission_user):
        """
        Mission timeline, a history of everything that happened during a mission, in json
        """
        order_fields = self._timeline_order_fields(request)
        if order_fields is None:
            return JsonResponse({
                'error': 'invalid_timeline_order',
                'message': 'Invalid timeline order',
            }, status=400)

        timeline_entries = self._timeline_entries(request, mission_user.mission)
        if timeline_entries is None:
            return HttpResponseBadRequest("Invalid timeline date filter")

        timeline_entries = timeline_entries.order_by(*order_fields)
        timeline = []
        for timeline_entry in timeline_entries:
            entry = timeline_entry.as_object()
            entry['can_edit'] = self.can_change_entry(mission_user, timeline_entry)
            timeline.append(entry)

        data = {
            'mission': mission_user.mission.as_object(mission_user.is_admin()),
            'timeline': timeline,
        }
        return JsonResponse(data)

    def get(self, request, mission_user):
        """
        Display the assets in this mission
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request, mission_user)
        data = {
            'mission': mission_user.mission,
        }
        return render(request, 'mission_timeline.html', data)

    @mission_open_required
    def post(self, request, mission_user):
        """
        Add a custom entry to the mission timeline
        """
        message = request.POST.get('message')
        url = request.POST.get('url')
        timestamp_raw = request.POST.get('timestamp')
        if timestamp_raw:
            timestamp = parse_datetime(timestamp_raw)
            if timestamp is None:
                return HttpResponseBadRequest("Invalid timestamp")
            if timezone.is_naive(timestamp):
                timestamp = timezone.make_aware(timestamp, timezone.get_current_timezone())
        else:
            timestamp = timezone.now()
        if message:
            entry = TimeLineEntry(mission=mission_user.mission, user=request.user, message=message, timestamp=timestamp, url=url, event_type='usr')
            entry.save()
            timeline_record_create(mission_user.mission, request.user, entry)
            return HttpResponse("Done")
        return HttpResponse("Failed")


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
@method_decorator(mission_can_add_organization, name="post")
class MissionOrganizationsView(View):
    """
    Show and add organizations to the mission
    """
    def as_json(self, mission, list_not_included) -> JsonResponse:
        """
        Mission Organizations as json
        """
        if list_not_included:
            orgs = [org.as_object() for org in Organization.objects.filter(~Exists(MissionOrganization.objects.filter(organization=OuterRef('pk'), mission=mission, removed__isnull=True)))]
            return JsonResponse(data={
                'organizations': orgs
            })
        mission_orgs = [mo.as_object() for mo in MissionOrganization.objects.filter(mission=mission, removed__isnull=True)]
        return JsonResponse(data={
            'organizations': mission_orgs
        })

    def get(self, request, mission_user):
        """
        Get a list of the organizations in this mission
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            list_not_included = request.GET.get('not_included', False)
            return self.as_json(mission_user.mission, list_not_included)
        return render(request, 'mission_organizations_list.html')

    @mission_open_required
    def post(self, request, mission_user):
        """
        Add an organization to this mission
        """
        form = None
        if request.method == 'POST':
            form = MissionOrganizationForm(request.POST)
            if form.is_valid():
                # Check if this organization is already in this mission
                try:
                    MissionOrganization.objects.get(organization=form.cleaned_data['organization'], mission=mission_user.mission)
                    return HttpResponseForbidden("Organization is already in this Mission")
                except ObjectDoesNotExist:
                    # Create the new mission<->organization
                    mission_user = MissionOrganization(mission=mission_user.mission, organization=form.cleaned_data['organization'], creator=request.user)
                    mission_user.save()
                    timeline_record_mission_organization_add(mission_user.mission, request.user, form.cleaned_data['organization'])
                    return HttpResponseRedirect(f'/mission/{mission_user.mission.pk}/details/')

        if form is None:
            form = MissionUserForm()

        return render(request, 'mission_user_add.html', {'form': form})


@method_decorator(login_required, name="dispatch")
@method_decorator(get_organization_from_id, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionOrganizationView(View):
    """
    Show and adjust the permissions of a organization in the mission
    """
    def as_json(self, mission_organization):
        """
        Mission Organization details, in json
        """
        return JsonResponse(mission_organization.as_object())

    def get(self, request, mission_user, organization):
        """
        Display the details of this organization in this mission
        """
        mission_organization = get_object_or_404(MissionOrganization, mission=mission_user.mission, organization=organization)
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(mission_organization)
        data = {
            'current_user': mission_user,
            'organization': mission_organization,
        }
        return render(request, 'mission_organization_details.html', data)

    def _set_organization_permissions(self, mission_user, mission_organization, permission_type, value):
        """
        Set mission organizations permissions
        """
        setattr(mission_organization, f'permissions_{permission_type}', value)
        timeline_record_mission_organization_update(mission_user.mission, mission_user.user, mission_organization.organization, permission_type, value)

    @mission_admin_required
    def post(self, request, mission_user, organization):
        """
        Update the permissions of an organization
        """
        if not mission_user.is_admin():
            return HttpResponseForbidden("Not an admin")
        add_organization = request.POST.get('add_organization', None)
        add_user = request.POST.get('add_user', None)

        if add_organization is not None and add_organization.lower() not in ["true", "false"]:
            return HttpResponseBadRequest()
        if add_user is not None and add_user.lower() not in ["true", "false"]:
            return HttpResponseBadRequest()

        if add_organization is not None or add_user is not None:
            with transaction.atomic():
                mission_organization = get_object_or_404(MissionOrganization, mission=mission_user.mission, organization=organization)
                if add_organization is not None:
                    self._set_organization_permissions(mission_user, mission_organization, 'organization_add', add_organization.lower() == "true")
                if add_user is not None:
                    self._set_organization_permissions(mission_user, mission_organization, 'user_add', add_user.lower() == "true")
                mission_organization.save()
        return HttpResponseRedirect(f'/mission/{mission_user.mission.pk}/details/')


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
@method_decorator(mission_can_add_user, name="post")
class MissionUsersView(View):
    """
    Show and add users to the mission
    """
    def as_json(self, mission, list_not_included) -> JsonResponse:
        """
        Mission Users as json
        """
        if list_not_included:
            users = [{'id': user.pk, 'username': user.username} for user in get_user_model().objects.filter(~Exists(MissionUser.objects.filter(user=OuterRef('pk'), mission=mission)))]
            return JsonResponse(data={
                'users': users
            })
        mission_users = [mu.as_object() for mu in MissionUser.objects.filter(mission=mission)]
        return JsonResponse(data={
            'users': mission_users
        })

    def get(self, request, mission_user):
        """
        Get a list of the users in this mission
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            list_not_included = request.GET.get('not_included', False)
            return self.as_json(mission_user.mission, list_not_included)
        return render(request, 'mission_organizations_list.html')

    @mission_open_required
    def post(self, request, mission_user):
        """
        Add a user to this mission
        """
        form = MissionUserForm(request.POST)
        if form.is_valid():
            # Check if this user is already in this mission
            try:
                mission_user = MissionUser.objects.get(user=form.cleaned_data['user'], mission=mission_user.mission)
                return HttpResponseForbidden("User is already in this Mission")
            except ObjectDoesNotExist:
                # Create the new mission<->user
                mission_user = MissionUser(mission=mission_user.mission, user=form.cleaned_data['user'], creator=request.user)
                mission_user.save()
                timeline_record_mission_user_add(mission_user.mission, request.user, form.cleaned_data['user'])
                return HttpResponseRedirect(f'/mission/{mission_user.mission.pk}/details/')
        if form is None:
            form = MissionUserForm()

        return render(request, 'mission_user_add.html', {'form': form})


@method_decorator(login_required, name="dispatch")
@method_decorator(get_user_from_id, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionUserView(View):
    """
    Show and adjust the permissions of a user in the mission
    """
    def as_json(self, target_mission_user):
        """
        Mission User details, in json
        """
        return JsonResponse(target_mission_user.as_object())

    def get(self, request, mission_user, user):
        """
        Display the details of this user in this mission
        """
        target_mission_user = get_object_or_404(MissionUser, mission=mission_user.mission, user=user)
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(target_mission_user)
        data = {
            'current_user': mission_user,
            'target_user': target_mission_user,
        }
        return render(request, 'mission_user_details.html', data)

    def _update_user_permissions(self, mission_user, target_mission_user, permission_type, value):
        """
        Set the permission (permission_type) on the mission user
        """
        setattr(target_mission_user, f"permissions_{permission_type}", value)
        timeline_record_mission_user_update(mission_user.mission, mission_user.user, target_mission_user, permission_type, value)

    @mission_admin_required
    def patch(self, request, mission_user, user):
        """
        Update the permissions of a user
        """
        if not mission_user.is_admin():
            return HttpResponseForbidden("Not an admin")
        if mission_user.user == user:
            return HttpResponseForbidden("Cannot modify yourself")
        try:
            body = json.loads(request.body)
        except ValueError:
            return HttpResponseBadRequest('Expected JSON body')
        admin = body.get('admin', None)
        add_organization = body.get('add_organization', None)
        add_user = body.get('add_user', None)

        if any(v is not None and not isinstance(v, bool) for v in (admin, add_organization, add_user)):
            return HttpResponseBadRequest('admin, add_organization and add_user must be booleans')

        if admin is not None or add_organization is not None or add_user is not None:
            target_mission_user = get_object_or_404(MissionUser, mission=mission_user.mission, user=user)
            if admin is not None:
                self._update_user_permissions(mission_user, target_mission_user, 'admin', admin)
            if add_organization is not None:
                self._update_user_permissions(mission_user, target_mission_user, 'organization_add', add_organization)
            if add_user is not None:
                self._update_user_permissions(mission_user, target_mission_user, 'user_add', add_user)
            target_mission_user.save()
        return HttpResponse('')


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionAssetsView(View):
    """
    View to manage assets in the mission
    """
    def as_json(self, request, mission_user):
        """
        Get the assets in this mission as json list
        """
        if request.GET.get('not_included', False):
            assets = get_my_assets_not_in_mission(mission_user.mission, mission_user.user)
            return JsonResponse({'assets': [a.as_object() for a in assets]})

        if _query_param_true(request, 'include_removed'):
            assets = MissionAsset.objects.filter(mission=mission_user.mission)
        else:
            assets = MissionAsset.objects.filter(mission=mission_user.mission, removed__isnull=True)
        return _mission_assets_json(assets.select_related('asset', 'asset__asset_type'))

    def get(self, request, mission_user):
        """
        Display the assets in this mission
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request, mission_user)
        return render(request, "mission/assets_view.html", {'mission_asset_add': MissionAssetForm(user=request.user, mission=mission_user.mission)})

    @mission_open_required
    def post(self, request, mission_user):
        """
        Add an asset to this mission
        """
        form = None
        form = MissionAssetForm(request.POST, user=request.user, mission=mission_user.mission)
        if form.is_valid():
            # Check if this asset is in any other missions currently
            if MissionAsset.objects.filter(asset=form.cleaned_data['asset'], removed__isnull=True).exists():
                return HttpResponseForbidden("Asset is already in another Mission")
            # Create the new mission<->asset
            mission_asset = MissionAsset(mission=mission_user.mission, asset=form.cleaned_data['asset'], creator=request.user)
            mission_asset.save()
            timeline_record_mission_asset_add(mission_user.mission, request.user, asset=form.cleaned_data['asset'])
            command = AssetCommand(asset=mission_asset.asset, issued_by=mission_user.user, command='RON', reason='Added to mission', mission=mission_user.mission)
            command.save()

            return HttpResponseRedirect(f'/mission/{mission_user.mission.pk}/details/')
        return HttpResponseNotFound()


@method_decorator(cross_mission_read, name="dispatch")
class MissionUserAssetsView(View):
    """
    Read-only asset metadata for aggregate mission maps.
    """
    http_method_names = ['get', 'head', 'options']

    def get(self, request, current_only):
        """
        Return assets from all missions visible to the current user.
        """
        user_mission_ids = MissionUser.objects.filter(
            user=request.user,
        ).values_list('mission_id', flat=True)
        org_ids = OrganizationMember.user_current(request.user).values_list('organization_id', flat=True)
        organization_mission_ids = MissionOrganization.objects.filter(
            organization_id__in=org_ids,
            removed__isnull=True,
        ).values_list('mission_id', flat=True)
        mission_filter = Q(mission_id__in=user_mission_ids)
        mission_filter |= Q(mission_id__in=organization_mission_ids)
        assets = MissionAsset.objects.filter(mission_filter).distinct()
        assets = restrict_to_token_organization(request, assets)
        if current_only:
            assets = assets.filter(mission__closed__isnull=True)
        if not _query_param_true(request, 'include_removed'):
            assets = assets.filter(removed__isnull=True)
        return _mission_assets_json(assets.select_related('asset', 'asset__asset_type'))


def mission_asset_is_owner(mission_user, asset, user):
    """
    Is this user allowed to act on this asset in this mission?
    """
    if mission_user.is_admin():
        return True

    if asset.owner == user:
        return True

    om_list = OrganizationMember.user_current(user=user)
    if len(om_list) > 0:
        orgs_list = [organization_member.organization for organization_member in om_list]
        if len(OrganizationAsset.objects.filter(asset=asset, organization__in=orgs_list).values_list('organization')) > 0:
            return True

    return False


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionAssetView(View):
    """Manage a single asset within a mission."""

    @mission_open_required
    def delete(self, request, mission_user, asset_id):
        """Remove an asset from the mission."""
        asset = get_object_or_404(Asset, pk=asset_id)
        mission_asset = get_object_or_404(MissionAsset, mission=mission_user.mission, asset=asset, removed__isnull=True)
        if not mission_asset_is_owner(mission_user, asset, request.user):
            return HttpResponseForbidden('Only assets owners or a mission admin can remove assets')
        mission_asset.remover = request.user
        mission_asset.removed = timezone.now()
        mission_asset.save()
        timeline_record_mission_asset_remove(mission_user.mission, request.user, asset=asset)
        AssetCommand(asset=mission_asset.asset, issued_by=mission_user.user, command='MC', reason='Removed from Mission', mission=mission_user.mission).save()
        return HttpResponse('')


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_asset_status_access, name="dispatch")
class MissionAssetStatusView(View):
    """View or update the status of an active mission assignment."""

    def as_json(self, request, mission_asset):
        """
        Return the current status as json
        """
        asset_status = MissionAssetStatus.current_for_asset(mission_asset)
        if asset_status is None:
            return HttpResponseNotFound()
        data = {
            'status': asset_status.as_object(),
        }
        return JsonResponse(data)

    def get(self, request, mission_asset):
        """Get the current asset status."""
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request, mission_asset)
        return render(request, "mission_asset_status.html", {'mission_asset': mission_asset})

    def post(self, request, mission_asset):
        """Set the status for this assignment."""
        value_id = request.POST.get('value_id')
        notes = request.POST.get('notes')
        status_value = get_object_or_404(MissionAssetStatusValue, pk=value_id)
        asset_status = MissionAssetStatus.objects.create(mission_asset=mission_asset, status=status_value, notes=notes)
        timeline_record_mission_asset_status(mission_asset.mission, user=request.user, asset=mission_asset.asset, status=status_value)
        return JsonResponse({'status': asset_status.as_object()})


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
class MissionAssetStatusValuesView(View):
    """
    View of possible mission asset status values
    """
    def as_json(self, request):
        """
        Return all possible asset status values as json
        """
        data = {
            'values': [v.as_object() for v in MissionAssetStatusValue.objects.all()],
        }
        return JsonResponse(data)

    def get(self, request):
        """
        Get the asset status values
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request)
        return render(request, "mission_asset_status_value.html")

    def post(self, request):
        """
        Create a new mission asset status value.
        """
        return create_catalog_entry(request, MissionAssetStatusValue)


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionExternalReferencesView(View):
    """
    Show/add the external references for this mission
    """
    def as_json(self, mission_user):
        """
        Mission external references, in json
        """
        external_references = MissionExternalReference.objects.filter(mission=mission_user.mission, deleted_at__isnull=True, replaced_at__isnull=True)

        data = {
            'mission': mission_user.mission.as_object(mission_user.is_admin()),
            'external_references': [external_reference.as_object() for external_reference in external_references],
        }
        return JsonResponse(data)

    def get(self, request, mission_user):
        """
        Display the external references of this mission
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(mission_user)
        data = {
            'mission': mission_user.mission,
        }
        return render(request, 'mission_external_references.html', data)

    @mission_open_required
    def post(self, request, mission_user):
        """
        Add an external reference to the mission
        """
        name = request.POST.get('name')
        code = request.POST.get('code')
        url = request.POST.get('url')
        notes = request.POST.get('notes')
        if name:
            entry = MissionExternalReference(mission=mission_user.mission, created_by=request.user, name=name, code=code, url=url, notes=notes)
            entry.save()
            timeline_record_external_reference_add(mission_user.mission, request.user, entry)
            return HttpResponse("Done")
        return HttpResponse("Failed")


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionExternalReferenceView(View):
    """
    update/delete an external reference for this mission
    """
    @mission_open_required
    def post(self, request, ext_ref_id, mission_user):
        """
        Update an external reference in the mission
        """
        extref = get_object_or_404(MissionExternalReference, mission=mission_user.mission, pk=ext_ref_id, deleted_at__isnull=True, replaced_at__isnull=True)
        name = request.POST.get('name')
        code = request.POST.get('code')
        url = request.POST.get('url')
        notes = request.POST.get('notes')
        if name:
            entry = MissionExternalReference(mission=mission_user.mission, created_by=request.user, name=name, code=code, url=url, notes=notes)
            entry.save()
            extref.replaced_at = timezone.now()
            extref.replaced_by_id = entry.pk
            extref.save()
            timeline_record_external_reference_update(mission=mission_user.mission, user=mission_user.user, old_external_reference=extref, external_reference=entry)
            return HttpResponse("Done")
        return HttpResponse("Failed")

    @mission_open_required
    def delete(self, request, ext_ref_id, mission_user):
        """
        Delete an external reference from the mission
        """
        extref = get_object_or_404(MissionExternalReference, mission=mission_user.mission, pk=ext_ref_id, deleted_at__isnull=True, replaced_at__isnull=True)
        extref.deleted_at = timezone.now()
        extref.deleted_by = request.user
        extref.save()
        timeline_record_external_reference_remove(mission=mission_user.mission, user=mission_user.user, external_reference=extref)
        return HttpResponse("Done")


@method_decorator(login_required, name='dispatch')
@method_decorator(mission_is_member, name='dispatch')
class AssetCommandSetView(View):
    """
    JSON API for reading form data and setting an asset command for a mission.
    """

    def get(self, request, mission_user):
        """
        Return the available assets, command choices, and which commands require a position.
        """
        mission_assets = MissionAsset.objects.filter(
            mission=mission_user.mission, removed__isnull=True
        ).select_related('asset')
        return JsonResponse({
            'assets': [{'id': ma.asset.pk, 'name': ma.asset.name} for ma in mission_assets],
            'commands': [{'value': v, 'label': l} for v, l in AssetCommand.COMMAND_CHOICES],
            'requires_position': list(AssetCommand.REQUIRES_POSITION),
        })

    @mission_open_required
    def post(self, request, mission_user):
        """
        Validate and create an AssetCommand; returns JSON status or field errors.
        """
        form = AssetCommandForm(request.POST, mission=mission_user.mission)
        if not form.is_valid():
            return JsonResponse({'errors': form.errors}, status=400)
        asset = form.cleaned_data['asset']
        if not user_can_command_asset(mission_user, asset):
            return HttpResponseForbidden("You do not have permission to command this asset")
        point = None
        if form.cleaned_data['command'] in AssetCommand.REQUIRES_POSITION:
            try:
                point = Point(float(request.POST.get('longitude')), float(request.POST.get('latitude')))
            except (ValueError, TypeError):
                return JsonResponse({'errors': {'position': ['Invalid lat/long']}}, status=400)
        AssetCommand(
            asset=asset,
            command=form.cleaned_data['command'],
            issued_by=request.user,
            reason=form.cleaned_data['reason'],
            position=point,
            mission=mission_user.mission,
        ).save()
        return JsonResponse({'status': 'Created'})


@method_decorator(login_required, name="dispatch")
@method_decorator(asset_is_operator, name="dispatch")
class AssetCommandView(View):
    """
    View the current asset command
    """
    def as_json(self, request, asset):
        """
        Return the current asset command as json
        """
        asset_command = AssetCommand.last_command_for_asset_to_json(asset)
        return JsonResponse({'command': asset_command})

    def get(self, request, asset):
        """
        Get the current asset command
        """
        return self.as_json(request, asset)

    def post(self, request, asset):
        """
        Allow setting the asset command response
        """
        command_id = request.POST.get('command_id')
        asset_command = get_object_or_404(AssetCommand, pk=command_id, asset=asset)
        type_str = request.POST.get('type')
        message = request.POST.get('message')
        if asset_command.responded_at is None:
            asset_command.responded_at = timezone.now()
            asset_command.responded_by = request.user
            asset_command.response_message = message
            asset_command.response_type = type_str
            asset_command.save()
        return self.as_json(request, asset)
