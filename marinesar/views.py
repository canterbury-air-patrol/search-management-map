"""
Views for marinesar

These views should only relate to presentation of the UI
"""

from django.core.exceptions import PermissionDenied
from django.db import connection as dbconn, transaction
from django.contrib.auth.decorators import login_required
from django.contrib.gis.geos import GEOSGeometry, LineString
from django.http import HttpResponseNotFound, HttpResponse
from django.shortcuts import render, get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_time
from django.utils.decorators import method_decorator
from django.views import View

from data.decorators import data_get_mission_id
from data.models import GeoTimeLabel
from data.view_helpers import to_geojson
from mission.decorators import mission_is_member, mission_open_required
from smm.input_helpers import InvalidInput, get_float, get_id, get_int, get_point, get_required, invalid_input_response
from tokens.helpers import cross_mission_read, restrict_to_token_organization

from .decorators import total_drift_from_type_id
from .models import MarineTotalDriftVector, MarineTotalDriftVectorCurrent, MarineTotalDriftVectorWind


def convert_time(time_value):
    """
    Convert user-entered time into supported format (i.e. inject :)
    """
    if ':' in time_value:
        return time_value
    return f'{time_value[:2]}:{time_value[2:]}'


def get_time(data, name):
    """
    Get a required time of day, as entered by the user
    """
    try:
        value = parse_time(convert_time(get_required(data, name)))
    except InvalidInput:
        raise
    except ValueError:
        value = None
    if value is None:
        raise InvalidInput(f"{name} must be a time")
    return value


def get_distance(data, name):
    """
    Get a required distance in nautical miles, converted to meters

    This is negative when a vector ends before it starts, which would show the
    drift going the wrong way. PostGIS can't project further than half way
    around the world.
    """
    return get_float(data, name, minimum=0, maximum=10800) * 1852


def get_direction(data, name):
    """
    Get a required direction in whole degrees, north can be entered as 0 or 360
    """
    return get_int(data, name, minimum=0, maximum=360) % 360


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MarineWorksheetView(View):
    """Marine search calculation sheets for a mission."""

    def get(self, request, mission_user, template):
        """Render the worksheet selected by the route."""
        return render(request, template, {'mission': mission_user.mission})


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
@method_decorator(invalid_input_response, name="dispatch")
class MarineVectorCreateView(View):
    """Create a Marine Total Drift Vector (GET previews, POST saves)."""

    def _compute_vector(self, user_data, mission_user, save):  # pylint: disable=R0914,R0915
        """Build the drift vector from user_data; persist it if save=True."""
        if mission_user.mission.is_closed():
            raise PermissionDenied("This mission is closed")
        vectors = []
        current_vectors = []
        wind_vectors = []
        poi_id = get_id(user_data, 'poi_id')
        # Scope the datum lookup to the current mission so a POI from another
        # mission cannot be attached as the datum (cross-mission data leakage).
        poi = get_object_or_404(GeoTimeLabel, pk=poi_id, geo_type='poi', mission=mission_user.mission)
        start_point = get_point(user_data, 'from_lat', 'from_lng')
        leeway_multiplier = get_float(user_data, 'leeway_multiplier', minimum=0)
        leeway_modifier = get_float(user_data, 'leeway_modifier', minimum=0)
        curr_count = get_int(user_data, 'curr_total', minimum=0)
        for i in range(curr_count):
            time_from = get_time(user_data, f'curr_{i}_from')
            time_to = get_time(user_data, f'curr_{i}_to')
            bearing = get_direction(user_data, f'curr_{i}_direction')
            distance = get_distance(user_data, f'curr_{i}_distance')
            speed = get_float(user_data, f'curr_{i}_speed', minimum=0)
            vector = {'order': i + 1, 'from': time_from, 'to': time_to, 'bearing': bearing, 'speed': speed, 'distance': distance}
            current_vectors.append(vector)
            vectors.append(vector)
        wind_count = get_int(user_data, 'wind_total', minimum=0)
        for i in range(wind_count):
            time_from = get_time(user_data, f'wind_{i}_from')
            time_to = get_time(user_data, f'wind_{i}_to')
            wind_from = get_direction(user_data, f'wind_{i}_from_direction')
            wind_speed = get_float(user_data, f'wind_{i}_speed', minimum=0)
            bearing = get_direction(user_data, f'wind_{i}_direction')
            distance = get_distance(user_data, f'wind_{i}_distance')
            vector = {'order': i + 1, 'from': time_from, 'to': time_to, 'wind_direction_from': wind_from, 'speed': wind_speed, 'bearing': bearing, 'distance': distance}
            wind_vectors.append(vector)
            vectors.append(vector)
        if not vectors:
            raise InvalidInput("At least one current or wind vector is required")
        points = [start_point]
        current_point = start_point
        query = (
            "SELECT ST_Project("
            "ST_SetSRID(ST_Point(%s, %s), 4326)::geography, %s, radians(%s)"
            ")"
        )
        for vector in vectors:
            with dbconn.cursor() as cursor:
                cursor.execute(query, [
                    float(current_point.x),
                    float(current_point.y),
                    float(vector['distance']),
                    float(vector['bearing'])
                ])
                reference_points = cursor.fetchone()
            current_point = GEOSGeometry(reference_points[0])
            points.append(current_point)
        total_drift_vector = MarineTotalDriftVector(
            geo=LineString(points), leeway_multiplier=leeway_multiplier, leeway_modifier=leeway_modifier,
            mission=mission_user.mission, created_by=mission_user.user, created_at=timezone.now(), datum=poi,
        )
        if save:
            # A vector without all of its parts would be misleading
            with transaction.atomic():
                total_drift_vector.save()
                for current in current_vectors:
                    MarineTotalDriftVectorCurrent(total_drift=total_drift_vector, order=current['order'], start_time=current['from'], end_time=current['to'], direction=current['bearing'], speed=current['speed']).save()
                for wind in wind_vectors:
                    MarineTotalDriftVectorWind(total_drift=total_drift_vector, order=wind['order'], start_time=wind['from'], end_time=wind['to'], wind_from_direction=wind['wind_direction_from'], wind_speed=wind['speed']).save()
        return total_drift_vector

    def get(self, request, mission_user):
        """Preview drift vector without saving."""
        return to_geojson(MarineTotalDriftVector, [self._compute_vector(request.GET, mission_user, save=False)])

    def post(self, request, mission_user):
        """Compute and save drift vector."""
        return to_geojson(MarineTotalDriftVector, [self._compute_vector(request.POST, mission_user, save=True)])


@method_decorator(login_required, name="dispatch")
@method_decorator(total_drift_from_type_id, name="dispatch")
@method_decorator(data_get_mission_id('tdv'), name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MarineVectorDetailView(View):
    """Get or delete a specific Marine Total Drift Vector."""

    def get(self, request, tdv, mission_user):  # pylint: disable=unused-argument
        """Return the vector as GeoJSON."""
        return to_geojson(MarineTotalDriftVector, [tdv])

    @mission_open_required
    def delete(self, request, tdv, mission_user):
        """Delete the vector."""
        if not tdv.delete(mission_user.user):
            if tdv.deleted_at:
                return HttpResponseNotFound("Drift Vector has already been deleted")
            if tdv.replaced_by is not None:
                return HttpResponseNotFound("Drift Vector has been replaced")
        return HttpResponse('Deleted')


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MarineVectorsAllView(View):
    """Current drift vectors for a mission."""

    def get(self, request, mission_user):
        """
        Get all the current Total Drift Vectors as geojson
        """
        return to_geojson(MarineTotalDriftVector, MarineTotalDriftVector.all_current(mission_user.mission))


@method_decorator(cross_mission_read, name="dispatch")
class MarineVectorsAllUserView(View):
    """Current drift vectors across visible missions."""

    def get(self, request, current_only):
        """
        Get all the current Total Drift Vectors as geojson (for all missions)
        """
        vectors = MarineTotalDriftVector.all_current_user(request.user, current_only=current_only)
        return to_geojson(MarineTotalDriftVector, restrict_to_token_organization(request, vectors))
