"""
Views for the map

These views should only relate to presentation of the UI
"""

from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.utils.decorators import method_decorator
from django.views import View

from mission.decorators import mission_is_member
from .models import MapTileLayer


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MapMainView(View):
    """Map for a single mission."""

    def get(self, request, mission_user):
        """
        Present the user the map
        """
        return render(request, 'map_main.html', {'mission': mission_user.mission})


@method_decorator(login_required, name="dispatch")
class UserMapView(View):
    """Show all or current missions visible to the user."""

    def get(self, request, scope):
        """Render the map for the selected mission scope."""
        return render(request, 'map_main.html', {'mission': scope})


@method_decorator(login_required, name="dispatch")
class TileLayerListView(View):
    """Active map layers in display order."""

    def get(self, request):
        """
        List the tile layers that are currently active
        """
        active_tile_layers = MapTileLayer.objects.filter(active=True).order_by('relativeOrder')
        data = {'layers': list(active_tile_layers.values())}

        return JsonResponse(data)
