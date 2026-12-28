"""
Views for map data

These views mostly cover the data that users can create/edit on the map.
Also, the asset tracks are handled here too.
"""


import contextlib
from io import TextIOWrapper
import csv
from datetime import datetime
import pytz

from django.http import HttpResponse, HttpResponseRedirect, HttpResponseBadRequest, JsonResponse, HttpResponseNotFound
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.gis.geos import Point
from django.shortcuts import get_object_or_404, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_POST

from smm.settings import TIME_ZONE
from assets.models import Asset
from organization.decorators import asset_is_recorder
from mission.decorators import mission_is_member, mission_is_member_open, mission_asset_get
from mission.models import AssetCommand
from tokens.helpers import cross_mission_read, restrict_to_token_organization
from .decorators import geotimelabel_from_type_id, geotimelabel_from_id, data_get_mission_id
from .models import AssetPointTime, GeoTimeLabel, UserPointTime
from .forms import UploadTyphoonData
from .view_helpers import to_geojson, to_kml, point_label_make, user_polygon_make, user_line_make, geotimelabel_replace


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class AssetsPositionLatestView(View):
    """Latest asset positions in one mission."""

    def get(self, request, mission_user):
        """
        Get the last position of each known asset
        """
        positions = AssetPointTime.objects.filter(
            mission=mission_user.mission
        ).order_by('asset', '-created_at').distinct('asset')
        return to_geojson(AssetPointTime, positions)


@method_decorator(cross_mission_read, name="dispatch")
class AssetsPositionLatestUserView(View):
    """Latest asset positions across visible missions."""

    def get(self, request, current_only):
        """
        Get the last position of each known asset from all missions
        """
        points = AssetPointTime.objects
        if current_only:
            points = points.filter(mission__closed__isnull=True)
        positions = points.filter(
            mission__missionuser__user=request.user
        )
        positions = restrict_to_token_organization(request, positions)
        positions = positions.order_by('asset', '-created_at').distinct('asset')
        return to_geojson(AssetPointTime, positions)


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(asset_is_recorder, name="dispatch")
class AssetRecordPositionView(View):
    """Record a position for a single asset."""

    def post(self, request, asset):
        """
        Record the current position of an asset.

        The owner or an authorized recorder can POST using a session or a
        write-enabled token in the Authorization or X-API-Key header.
        Query-string tokens are accepted only on designated KML routes.

        Return the last command that applies to an object
        """
        lat = request.POST.get('lat')
        lon = request.POST.get('lon')
        fix = request.POST.get('fix')
        alt = request.POST.get('alt')
        heading = request.POST.get('heading')

        point = None
        with contextlib.suppress(ValueError, TypeError):
            point = Point(float(lon), float(lat))
        try:
            fix = int(fix)
        except (TypeError, ValueError):
            fix = None
        try:
            heading = int(heading)
        except (TypeError, ValueError):
            heading = None
        try:
            alt = float(alt)
        except (TypeError, ValueError):
            alt = None

        mission_asset = mission_asset_get(asset)
        if mission_asset is not None:
            if point:
                AssetPointTime(asset=asset, geo=point, created_by=request.user, alt=alt, heading=heading, fix=fix, mission=mission_asset.mission).save()
            else:
                return HttpResponseBadRequest("Invalid lat/lon")

            return JsonResponse(AssetCommand.last_command_for_asset_to_json(asset))

        return HttpResponse("Continue")


def asset_position_history(request, asset_id, mission=None, user=None, current_only=False):
    """
    Get the full track from an asset.

    When from is provided, only points after the timestamp from are considered.
    """
    oldest = 'first'
    since = None
    if request.method == 'GET':
        since = request.GET.get('from')
        if request.GET.get('oldest'):
            oldest = request.GET.get('oldest')

    asset = get_object_or_404(Asset, pk=asset_id)

    positions = AssetPointTime.objects
    if mission is not None:
        positions = positions.filter(mission=mission)
    elif user is not None:
        positions = positions.filter(mission__missionuser__user=user)
        positions = restrict_to_token_organization(request, positions)
        if current_only:
            positions = positions.filter(mission__closed__isnull=True)
    positions = positions.filter(asset=asset)
    if since is not None:
        positions = positions.filter(created_at__gt=since)
    if oldest == 'last':
        positions = positions.order_by('created_at')
    else:
        positions = positions.order_by('-created_at')

    return to_geojson(AssetPointTime, positions)


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class AssetPositionHistoryMissionView(View):
    """Asset track in one mission."""

    def get(self, request, mission_user, asset_id):
        """
        Get the full track from an asset.

        When from is provided, only points after the timestamp from are considered.
        """
        return asset_position_history(request, asset_id, mission=mission_user.mission)


@method_decorator(cross_mission_read, name="dispatch")
class AssetPositionHistoryUserView(View):
    """Asset track across visible missions."""

    def get(self, request, asset_id, current_only):
        """
        Get the full track from an asset.

        When from is provided, only points after the timestamp from are considered.
        """
        return asset_position_history(request, asset_id, user=request.user, current_only=current_only)


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class UsersPositionLatestView(View):
    """Latest user positions in one mission."""

    def get(self, request, mission_user):
        """
        Get the last position of each of the known users
        """
        positions = UserPointTime.objects.filter(
            mission=mission_user.mission
        ).order_by('user', '-created_at').distinct('user')
        return to_geojson(UserPointTime, positions)


@method_decorator(cross_mission_read, name="dispatch")
class UsersPositionLatestUserView(View):
    """Latest user positions across visible missions."""

    def get(self, request, current_only):
        """
        Get the last position of each of the known users from all missions
        """
        points = UserPointTime.objects
        if current_only:
            points = points.filter(mission__closed__isnull=True)
        positions = points.filter(
            mission__missionuser__user=request.user
        )
        positions = restrict_to_token_organization(request, positions)
        positions = positions.order_by('user', '-created_at').distinct('user')
        return to_geojson(UserPointTime, positions)


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member_open, name="dispatch")
class UserRecordPositionView(View):
    """Record a position for a single user."""

    def post(self, request, mission_user, user):
        """
        Record the signed-in user's own position in an open mission.
        """
        if request.user.username != user:
            return HttpResponse('Unauthorized', status=401)

        lat = request.POST.get('lat')
        lon = request.POST.get('lon')
        alt = request.POST.get('alt')

        point = None
        with contextlib.suppress(ValueError, TypeError):
            point = Point(float(lon), float(lat))
        try:
            alt = float(alt)
        except (TypeError, ValueError):
            alt = None

        if point:
            UserPointTime(user=request.user, geo=point, created_by=request.user, alt=alt, mission=mission_user.mission).save()
        else:
            return HttpResponseBadRequest("Invalid lat/lon")

        return HttpResponse("Okay")


def user_position_history(request, user, mission=None, requesting_user=None, current_only=False):
    """
    Get the full track from an asset.

    When from is provided, only points after the timestamp from are considered.
    """
    oldest = 'first'
    since = None
    if request.method == 'GET':
        since = request.GET.get('from')
        if request.GET.get('oldest'):
            oldest = request.GET.get('oldest')

    user_object = get_object_or_404(get_user_model(), username=user)

    positions = UserPointTime.objects
    if mission is not None:
        positions = positions.filter(mission=mission)
    elif requesting_user is not None:
        positions = positions.filter(mission__missionuser__user=requesting_user)
        positions = restrict_to_token_organization(request, positions)
        if current_only:
            positions = positions.filter(mission__closed__isnull=True)
    positions = positions.filter(user=user_object)
    if since is not None:
        positions = positions.filter(created_at__gt=since)
    if oldest == 'last':
        positions = positions.order_by('created_at')
    else:
        positions = positions.order_by('-created_at')

    return to_geojson(UserPointTime, positions)


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class UserPositionHistoryMissionView(View):
    """User track in one mission."""

    def get(self, request, mission_user, user):
        """
        Get the full track from a user.
        In a specific mission.

        When from is provided, only points after the timestamp from are considered.
        """
        return user_position_history(request, user, mission=mission_user.mission)


@method_decorator(cross_mission_read, name="dispatch")
class UserPositionHistoryUserView(View):
    """User track across visible missions."""

    def get(self, request, user, current_only):
        """
        Get the full track for a user.
        Across all (current) missions.

        When from is provided, only points after the timestamp from are considered.
        """
        return user_position_history(request, user, requesting_user=request.user, current_only=current_only)


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionGeoListView(View):
    """Current geometry of one type in a mission."""

    def get(self, request, mission_user, geo_type, kml=False):
        """Export the same selection as KML or GeoJSON."""
        labels = GeoTimeLabel.all_current_of_geo(mission_user.mission, geo_type=geo_type)
        return to_kml(GeoTimeLabel, labels) if kml else to_geojson(GeoTimeLabel, labels)


@method_decorator(cross_mission_read, name="dispatch")
class UserGeoListView(View):
    """Current geometry across visible missions."""

    def get(self, request, geo_type, current_only=False):
        """Respect organization scope for both open and historical missions."""
        labels = GeoTimeLabel.all_current_of_geo_user(request.user, geo_type, current_only=current_only)
        return to_geojson(GeoTimeLabel, restrict_to_token_organization(request, labels))


GEO_EDITORS = {
    'poi': ('POI', point_label_make),
    'polygon': ('Polygon', user_polygon_make),
    'line': ('Line', user_line_make),
}


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member_open, name="dispatch")
class GeoCreateView(View):
    """Add geometry to an open mission."""

    def post(self, request, mission_user, geo_type):
        """Use the geometry parser selected by the route."""
        _, create = GEO_EDITORS[geo_type]
        return create(request, mission=mission_user.mission)


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(geotimelabel_from_type_id, name="dispatch")
@method_decorator(data_get_mission_id(arg_name='usergeo'), name="dispatch")
@method_decorator(mission_is_member_open, name="dispatch")
class GeoReplaceView(View):
    """Replace geometry in an open mission."""

    def post(self, request, mission_user, usergeo):
        """Use the type verified when resolving the original label."""
        label, create = GEO_EDITORS[usergeo.geo_type]
        return geotimelabel_replace(request, label, usergeo, mission_user.mission, create)


@method_decorator(login_required, name="dispatch")
@method_decorator(geotimelabel_from_id, name="dispatch")
@method_decorator(data_get_mission_id(arg_name='usergeo'), name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class GeoDataView(View):
    """
    View of mission data
    """
    def as_json(self, request, usergeo):
        """
        Return the geo data as an object
        """
        return to_geojson(GeoTimeLabel, [usergeo])

    def get(self, request, usergeo, mission_user):
        """
        Get the geo data
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request, usergeo)
        return render(request, "data/usergeo_details.html", {'userGeoId': usergeo.pk, 'missionId': mission_user.mission.pk})

    def delete(self, request, usergeo, mission_user):
        """
        Delete this geo data from the mission
        """
        if not usergeo.delete(mission_user.user):
            if usergeo.deleted_at:
                return HttpResponseNotFound(f"This {usergeo.human_type()} has already been deleted")
            if usergeo.replaced_by is not None:
                return HttpResponseNotFound(f"This {usergeo.human_type()} has been replaced")
        return HttpResponse("Deleted")


def convert_typhoon_time(timestamp):
    """
    Convert the time format the typhoon H produces to one we can store.
    The timezone of the data is assumed to be the currently configured one.
    """
    parts = timestamp.split(' ')
    date = parts[0]
    year = int(date[:4])
    month = int(date[4:6])
    day = int(date[6:8])
    time = parts[1].split(':')
    hour = int(time[0])
    minute = int(time[1])
    sec = int(time[2])
    msecs = int(time[3])
    return datetime(year, month, day, hour, minute, sec, msecs, tzinfo=pytz.timezone(TIME_ZONE)), sec


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member_open, name="dispatch")
class TyphoonUploadView(View):
    """Import a Typhoon H telemetry file as an asset track."""

    def _render_form(self, request, form):
        form.fields['asset'].queryset = Asset.objects.filter(owner=request.user)
        return render(request, 'typhoon-upload.html', {'form': form})

    def get(self, request, **kwargs):
        """Offer the current user's assets."""
        return self._render_form(request, UploadTyphoonData())

    def post(self, request, mission_user):
        """Save one position per second of GPS telemetry."""
        form = UploadTyphoonData(request.POST, request.FILES)
        if form.is_valid():
            with TextIOWrapper(request.FILES['telemetry'].file, encoding=request.encoding) as file:
                reader = csv.DictReader(file)
                last_second = -1
                for row in reader:
                    if row['gps_used'] == 'true':
                        point = Point(float(row['longitude']), float(row['latitude']))
                        timestring, seconds = convert_typhoon_time(row[''])
                        if seconds != last_second:
                            AssetPointTime(asset=form.cleaned_data['asset'], alt=float(row['altitude']), heading=float(row['yaw']), point=point, created_at=timestring, created_by=mission_user.user).save()
                            last_second = seconds
            return HttpResponseRedirect('/')
        return self._render_form(request, form)
