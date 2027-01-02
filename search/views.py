"""
Define the views for creating and managing searching.

Basic overview of presented API:
- Find a search by asset type
- Accept a search for an asset
- Complete a search
- Abandon/Partially complete a search
- Foreach search type:
 - Create
 - List all incomplete searches
 - List all completed searches
 - Details
"""
import hashlib
import json

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseGone,
    HttpResponseNotFound,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, render
from django.contrib.auth.decorators import login_required
from django.contrib.gis.geos import Point
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_http_methods, require_POST

from assets.models import AssetType, Asset
from organization.decorators import asset_id_in_get_post, asset_is_operator, user_can_operate_asset
from data.decorators import data_get_mission_id
from data.models import GeoTimeLabel
from data.view_helpers import to_kml, to_geojson
from mission.models import MissionAsset, AssetCommand
from mission.decorators import mission_is_member, mission_is_member_open, mission_asset_get_mission, mission_asset_get, mission_user_get, mission_closed_response
from mission.helpers import user_can_command_asset
from smm.input_helpers import InvalidInput, get_float, get_id, get_int, invalid_input_response
from timeline.helpers import timeline_record_search_finished
from tokens.helpers import (
    cross_mission_read,
    get_api_token,
    token_auth_allowed,
    check_token_scope,
    restrict_to_token_organization,
    token_allows_read,
    token_allows_write,
    token_request_requires_write,
)
from .decorators import search_from_id
from .models import Search, SearchCreation, SearchParams, ExpandingBoxSearchParams, TrackLineCreepingSearchParams, TERMINAL_COMPLETED, TERMINAL_DELETED, TERMINAL_REPLACED, search_terminal_state
from .view_helpers import check_searches_in_progress


def get_search_datum(request, geo_id, geo_type):
    """
    Load a search datum geometry and verify the user is a member of its mission.

    Search creation/preview is mission-scoped via the datum's mission, but the
    views only require login. Without this check an authenticated non-member
    could create or preview a search against another mission's geometry by id.
    mission_user_get raises Http404 for non-members, matching mission_is_member.
    """
    # Even a saved search returns geometry derived from the existing datum.
    if not token_allows_read(request) or (token_request_requires_write(request) and not token_allows_write(request)):
        raise PermissionDenied()
    geo = get_object_or_404(GeoTimeLabel.objects.select_related('mission'), pk=geo_id, geo_type=geo_type)
    if not check_token_scope(request, mission=geo.mission):
        raise Http404()
    mission_user_get(geo.mission_id, request.user)
    if geo.mission.is_closed():
        raise PermissionDenied("This mission is closed")
    return geo


# PostGIS can't project further than half way around the world, and the last
# corner of an expanding box is sqrt(2) * iterations * sweep width away.
MAX_WIDTH = 100000
MAX_ITERATIONS = 100


def _parse_first_bearing(value) -> int:
    """Return value as int, defaulting to 0 for missing or non-numeric input."""
    try:
        bearing = int(value)
    except (TypeError, ValueError):
        return 0
    if not 0 <= bearing <= 360:
        raise InvalidInput("first_bearing must be between 0 and 360")
    return bearing


def _parse_sweep_width(data) -> int:
    """Return the sweep width in whole meters. Zero would never cover the area."""
    return int(get_float(data, 'sweep_width', minimum=1, maximum=MAX_WIDTH))


@method_decorator(login_required, name="dispatch")
@method_decorator(asset_id_in_get_post, name="dispatch")
@method_decorator(mission_asset_get_mission, name="dispatch")
class FindNextSearchView(View):
    """Find next search."""

    def get(self, request, asset, mission):
        """Use coordinates from the query string."""
        return self._find(request.GET, asset, mission)

    def post(self, request, asset, mission):
        """Use coordinates from the submitted form."""
        return self._find(request.POST, asset, mission)

    def _find(self, coordinates, asset, mission):
        """
        Find the next search for this asset
        Order of preference:
        - Current in progress search for this specific asset
        - Oldest queued search for this specific asset
        - Oldest queued search for this asset type
        - Geographically closest search for the asset type
        """
        try:
            lat = float(coordinates.get('latitude'))
            long = float(coordinates.get('longitude'))
        except (ValueError, TypeError):
            return HttpResponseBadRequest('Invalid lat or long')

        point = Point(long, lat, srid=4326)

        def search_data(search):
            data = {
                'object_url': f"/search/{search.pk}/",
                'distance': int(search.distance_from(point)),
                'length': int(search.length()),
                'sweep_width': int(search.sweep_width),
            }
            return JsonResponse(data)

        # If this asset already has a search in progress, only offer that
        search = check_searches_in_progress(mission, asset)

        if search is None:
            search = Search.oldest_queued_for_asset(mission, asset)

        if search is None:
            # Check for the oldest queue entry for this asset
            search = Search.oldest_queued_for_asset_type(mission, asset.asset_type, exclude_asset=asset)

        if search is None:
            search = Search.find_closest(mission, asset.asset_type, point, exclude_asset=asset)

        if search:
            return search_data(search)

        return HttpResponseNotFound("No suitable searches exist")


def check_search_state(search, action, asset):
    """
    Check the current state of a search and provide
    a suitable error response if it's not suitable for desired action
    """
    # pylint: disable=R0911
    terminal_state = search_terminal_state(search)
    if terminal_state == TERMINAL_DELETED:
        return HttpResponseForbidden("Search has been deleted")
    if terminal_state == TERMINAL_REPLACED:
        return HttpResponseNotFound("Search has been replaced")
    if terminal_state == TERMINAL_COMPLETED:
        return HttpResponseForbidden("Search already completed")

    if action == 'begin':
        if search.inprogress_by is not None and search.inprogress_by != asset:
            return HttpResponseForbidden("Search already in progress")
    elif action in ('queue', 'delete'):
        if search.inprogress_by is not None:
            return HttpResponseForbidden("Search currently in progress")
    elif action == 'complete':
        if search.inprogress_by is None or search.inprogress_by.id != asset.id:
            return HttpResponseForbidden("Search not in progress by this asset")
    elif action == 'abandon':
        if search.inprogress_by is None:
            return HttpResponseForbidden("Search is not in progress")

    return None


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(asset_id_in_get_post, name="dispatch")
@method_decorator(mission_asset_get_mission, name="dispatch")
class SearchBeginView(View):
    """Assign a search to an asset."""

    def post(self, request, search_id, asset, mission):
        """
        An asset has accepted a search

        Mark the search as inprogress with the specified asset
        """
        search = get_object_or_404(Search, pk=search_id)

        closed = mission_closed_response(mission)
        if closed is not None:
            return closed

        if search.mission != mission:
            return HttpResponseForbidden("Asset not currently assigned to the mission this search is in.")

        error = check_search_state(search, 'begin', asset)
        if error is not None:
            return error

        inprogress_search = check_searches_in_progress(mission, asset)
        if inprogress_search is not None and inprogress_search != search:
            return HttpResponseForbidden("Asset already has a search in progress.")

        if search.set_inprogress_by(asset, request.user):
            return to_geojson(Search, [search])

        return HttpResponseNotFound('Try Again')


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(asset_id_in_get_post, name="dispatch")
@method_decorator(mission_asset_get_mission, name="dispatch")
class SearchFinishedView(View):
    """Record completion of an assigned search."""

    def post(self, request, search_id, asset, mission):
        """
        A search has been completed
        """
        search = get_object_or_404(Search, pk=search_id)

        closed = mission_closed_response(mission)
        if closed is not None:
            return closed

        error = check_search_state(search, 'complete', asset)
        if error is not None:
            return error

        search.completed_at = timezone.now()
        search.completed_by = asset
        search.save()

        timeline_record_search_finished(mission, request.user, asset, search)

        return HttpResponse("Completed")


@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(search_from_id, name="dispatch")
@method_decorator(data_get_mission_id(arg_name='search'), name="dispatch")
@method_decorator(mission_is_member_open, name="dispatch")
class SearchAbandonView(View):
    """Release an asset from its current search."""

    def post(self, request, search, mission_user):
        """
        Take the asset currently conducting this search off it

        The asset is resolved from the search rather than supplied by the caller:
        the search geojson carries inprogress_by as an asset name, not a pk.

        Issuing the command is the whole action - the release itself hangs off
        AssetCommand, so the command and the release can't diverge.
        """
        error = check_search_state(search, 'abandon', None)
        if error is not None:
            return error

        if not user_can_command_asset(mission_user, search.inprogress_by):
            return JsonResponse({'errors': {'__all__': ['You do not have permission to command this asset']}}, status=403)

        reason = request.POST.get('reason', '').strip()
        if not reason:
            return JsonResponse({'errors': {'reason': ['This field is required.']}}, status=400)

        AssetCommand(
            asset=search.inprogress_by,
            command='AS',
            issued_by=request.user,
            reason=reason,
            mission=mission_user.mission,
        ).save()

        return HttpResponse("Success")


def _queue_search(request, search, mission_user):
    """
    Queue a search for an asset type or specific asset.
    """
    if search.queued_at:
        return HttpResponseForbidden(f"This search is already queued for {search.get_match()}")

    asset = None
    if 'asset' in request.POST:
        asset = get_object_or_404(Asset, pk=request.POST['asset'])
        # Make sure this asset is a member of this mission
        get_object_or_404(MissionAsset, mission=mission_user.mission, asset=asset, removed__isnull=True)

    if search.queue_search(mission_user=mission_user, asset=asset):
        return HttpResponse("Success")

    return HttpResponseNotFound("Unable")


def _unqueue_search(search, mission_user):
    """
    Remove a search from the queue.
    """
    if not search.queued_at:
        return HttpResponseForbidden("This search is not queued")

    if search.unqueue_search(mission_user=mission_user):
        return HttpResponse("Success")

    return HttpResponseNotFound("Unable")


@method_decorator(require_http_methods(["POST", "DELETE"]), name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(search_from_id, name="dispatch")
@method_decorator(data_get_mission_id(arg_name='search'), name="dispatch")
@method_decorator(mission_is_member_open, name="dispatch")
class SearchQueueView(View):
    """Manage queued searches in an open mission."""

    def post(self, request, search, mission_user):
        """Queue the search for an asset or asset type."""
        error = check_search_state(search, 'queue', None)
        if error is not None:
            return error
        return _queue_search(request, search, mission_user)

    def delete(self, request, search, mission_user):
        """Remove the search from the queue."""
        error = check_search_state(search, 'delete', None)
        if error is not None:
            return error
        return _unqueue_search(search, mission_user)


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionSearchListView(View):
    """Searches in a single mission filtered by progress."""

    kml = False

    def get(self, request, mission_user, started, finished):
        """Export matching searches as KML or GeoJSON."""
        searches = Search.all_current(mission_user.mission, started=started, finished=finished)
        return to_kml(Search, searches) if self.kml else to_geojson(Search, searches)


@method_decorator(cross_mission_read, name="dispatch")
class UserSearchListView(View):
    """Searches across visible missions filtered by progress."""

    def get(self, request, current_only, started, finished):
        """Limit results to missions visible to both the owner and token."""
        searches = Search.all_current_user(request.user, current_only=current_only, started=started, finished=finished)
        return to_geojson(Search, restrict_to_token_organization(request, searches))


def _search_request_hash(path, params):
    """Compare the inputs used to generate the search after parsing defaults and numbers."""
    datum = params.from_geo()
    payload = (path, datum.mission_id, datum.pk, params.asset_type().pk, params.sweep_width())
    if isinstance(params, ExpandingBoxSearchParams):
        payload += (params.iterations(), params.first_bearing())
    elif isinstance(params, TrackLineCreepingSearchParams):
        payload += (params.width(),)
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def _save_search(request, create, params):
    """Handle retries only after the view has authorized the datum and parsed inputs."""
    key = request.headers.get('Idempotency-Key')
    if key is None:
        return to_geojson(Search, [create(params, save=True)])
    if not key.strip() or len(key) > 255:
        return HttpResponseBadRequest("Invalid Idempotency-Key")
    token = get_api_token(request)
    identity = (request.user.pk, token.pk if token else None, key)
    key_hash = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    request_hash = _search_request_hash(request.path_info, params)

    # The unique key serializes concurrent inserts. A failed save rolls back
    # the reservation, search and timeline entry together.
    with transaction.atomic():
        creation, reserved = SearchCreation.objects.get_or_create(
            key_hash=key_hash, defaults={'request_hash': request_hash},
        )
        if reserved:
            creation.search = create(params, save=True)
            creation.save(update_fields=['search'])
        elif creation.request_hash != request_hash:
            return HttpResponse("Idempotency-Key already used for another request", status=409)
        elif creation.search.deleted_at is not None:
            return HttpResponseGone("Search has been deleted")
        return to_geojson(Search, [creation.search])


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class SectorSearchCreateView(View):
    """Create a sector search"""

    def get(self, request):
        """Preview a sector search without saving"""
        poi = get_search_datum(request, get_id(request.GET, 'poi_id'), 'poi')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.GET, 'asset_type_id'))
        params = SearchParams(poi, asset_type, request.user, _parse_sweep_width(request.GET))
        return to_geojson(Search, [Search.create_sector_search(params, save=False)])

    def post(self, request):
        """Create and save a sector search"""
        poi = get_search_datum(request, get_id(request.POST, 'poi_id'), 'poi')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.POST, 'asset_type_id'))
        params = SearchParams(poi, asset_type, request.user, _parse_sweep_width(request.POST))
        return _save_search(request, Search.create_sector_search, params)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class ExpandingBoxSearchCreateView(View):
    """Create an expanding box search"""

    def get(self, request):
        """Preview an expanding box search without saving"""
        poi = get_search_datum(request, get_id(request.GET, 'poi_id'), 'poi')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.GET, 'asset_type_id'))
        sweep_width = _parse_sweep_width(request.GET)
        first_bearing = _parse_first_bearing(request.GET.get('first_bearing'))
        params = ExpandingBoxSearchParams(poi, asset_type, request.user, sweep_width, get_int(request.GET, 'iterations', minimum=1, maximum=MAX_ITERATIONS), first_bearing)
        return to_geojson(Search, [Search.create_expanding_box_search(params, save=False)])

    def post(self, request):
        """Create and save an expanding box search"""
        poi = get_search_datum(request, get_id(request.POST, 'poi_id'), 'poi')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.POST, 'asset_type_id'))
        sweep_width = _parse_sweep_width(request.POST)
        first_bearing = _parse_first_bearing(request.POST.get('first_bearing'))
        params = ExpandingBoxSearchParams(poi, asset_type, request.user, sweep_width, get_int(request.POST, 'iterations', minimum=1, maximum=MAX_ITERATIONS), first_bearing)
        return _save_search(request, Search.create_expanding_box_search, params)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class TrackLineSearchCreateView(View):
    """Create a track line search"""

    def get(self, request):
        """Preview a track line search without saving"""
        line = get_search_datum(request, get_id(request.GET, 'line_id'), 'line')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.GET, 'asset_type_id'))
        params = SearchParams(line, asset_type, request.user, _parse_sweep_width(request.GET))
        return to_geojson(Search, [Search.create_track_line_search(params, save=False)])

    def post(self, request):
        """Create and save a track line search"""
        line = get_search_datum(request, get_id(request.POST, 'line_id'), 'line')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.POST, 'asset_type_id'))
        params = SearchParams(line, asset_type, request.user, _parse_sweep_width(request.POST))
        return _save_search(request, Search.create_track_line_search, params)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class ShoreLineSearchCreateView(View):
    """Create a shore line search"""

    def get(self, request):
        """Preview a shore line search without saving"""
        line = get_search_datum(request, get_id(request.GET, 'line_id'), 'line')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.GET, 'asset_type_id'))
        params = SearchParams(line, asset_type, request.user, _parse_sweep_width(request.GET))
        return to_geojson(Search, [Search.create_shore_line_search(params, save=False)])

    def post(self, request):
        """Create and save a shore line search"""
        line = get_search_datum(request, get_id(request.POST, 'line_id'), 'line')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.POST, 'asset_type_id'))
        params = SearchParams(line, asset_type, request.user, _parse_sweep_width(request.POST))
        return _save_search(request, Search.create_shore_line_search, params)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class TrackCreepingLineSearchCreateView(View):
    """Create a track creeping line search"""

    def get(self, request):
        """Preview a track creeping line search without saving"""
        line = get_search_datum(request, get_id(request.GET, 'line_id'), 'line')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.GET, 'asset_type_id'))
        params = TrackLineCreepingSearchParams(line, asset_type, request.user, _parse_sweep_width(request.GET), int(get_float(request.GET, 'width', minimum=0, maximum=MAX_WIDTH)))
        return to_geojson(Search, [Search.create_track_line_creeping_search(params, save=False)])

    def post(self, request):
        """Create and save a track creeping line search"""
        line = get_search_datum(request, get_id(request.POST, 'line_id'), 'line')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.POST, 'asset_type_id'))
        params = TrackLineCreepingSearchParams(line, asset_type, request.user, _parse_sweep_width(request.POST), int(get_float(request.POST, 'width', minimum=0, maximum=MAX_WIDTH)))
        return _save_search(request, Search.create_track_line_creeping_search, params)


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(login_required, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class PolygonCreepingLineSearchCreateView(View):
    """Create a polygon creeping line search"""

    def get(self, request):
        """Preview a polygon creeping line search without saving"""
        poly = get_search_datum(request, get_id(request.GET, 'poly_id'), 'polygon')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.GET, 'asset_type_id'))
        params = SearchParams(poly, asset_type, request.user, _parse_sweep_width(request.GET))
        return to_geojson(Search, [Search.create_polygon_creeping_line_search(params, save=False)])

    def post(self, request):
        """Create and save a polygon creeping line search"""
        poly = get_search_datum(request, get_id(request.POST, 'poly_id'), 'polygon')
        asset_type = get_object_or_404(AssetType, pk=get_id(request.POST, 'asset_type_id'))
        params = SearchParams(poly, asset_type, request.user, _parse_sweep_width(request.POST))
        return _save_search(request, Search.create_polygon_creeping_line_search, params)


@method_decorator(login_required, name="dispatch")
@method_decorator(search_from_id, name="dispatch")
@method_decorator(token_auth_allowed, name="dispatch")
class SearchView(View):
    """
    View of a specific search
    """
    def dispatch(self, request, *args, **kwargs):
        """Allow the conducting asset to retrieve its route without mission membership."""
        search = kwargs['search']
        wants_json = 'application/json' in request.headers.get('Accept', '')
        if request.method in ('GET', 'HEAD') and wants_json and self.can_read_route(request, search):
            return to_geojson(Search, [search])
        return self.mission_dispatch(request, *args, mission_id=search.mission_id, **kwargs)

    @staticmethod
    def can_read_route(request, search):
        """Check current operator rights and assignment even for previously issued tokens."""
        if get_api_token(request) is None or not token_allows_read(request):
            return False
        asset = search.inprogress_by
        if asset is None or search_terminal_state(search) is not None:
            return False
        if not check_token_scope(request, asset=asset) or not user_can_operate_asset(request.user, asset):
            return False
        return MissionAsset.objects.filter(asset=asset, mission_id=search.mission_id, removed__isnull=True).exists()

    @method_decorator(mission_is_member)
    def mission_dispatch(self, request, *args, **kwargs):
        """Retain mission authorization for all other requests."""
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, search, mission_user):
        """
        Show the search details
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return to_geojson(Search, [search])
        return render(request, 'search/search_details.html', {'searchId': search.pk, 'missionId': mission_user.mission.pk})

    def delete(self, request, search, mission_user):
        """
        Delete the search, assuming the constraints are satisfied
        """
        error = check_search_state(search, 'delete', None)
        if error is not None:
            return error

        if search.delete(mission_user.user):
            return HttpResponse('Success')

        return HttpResponseNotFound('Unable')


@method_decorator(login_required, name="dispatch")
@method_decorator(asset_is_operator, name="dispatch")
class AssetMissionView(View):
    """
    Mission/search context for an asset: last command, active mission, and searches.
    """
    def get(self, request, asset):
        """
        Return mission/search context for this asset as JSON.
        """
        data = {
            'last_command': AssetCommand.last_command_for_asset_to_json(asset),
        }
        mission_asset = mission_asset_get(asset)
        if mission_asset is not None:
            data['mission_id'] = mission_asset.mission.pk
            data['mission_name'] = mission_asset.mission.mission_name

            current_search = check_searches_in_progress(mission_asset.mission, asset)
            if current_search is not None:
                data['current_search_id'] = current_search.pk
            queued_search = Search.oldest_queued_for_asset(mission_asset.mission, asset)
            if queued_search is not None:
                data['queued_search_id'] = queued_search.pk

        return JsonResponse(data)
