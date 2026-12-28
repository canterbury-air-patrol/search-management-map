"""
Views for dealing with images uploaded by users

"""

import json

from django.http import HttpResponseBadRequest, HttpResponseRedirect, FileResponse, HttpResponse
from django.contrib.auth.decorators import login_required
from django.contrib.gis.geos import Point
from django.utils.decorators import method_decorator
from django.views import View

from mission.decorators import mission_is_member, mission_is_member_no_variable, mission_open_required
from data.decorators import data_get_mission_id
from data.view_helpers import to_geojson
from timeline.helpers import timeline_record_image_priority_changed
from tokens.helpers import cross_mission_read, restrict_to_token_organization

from .decorators import image_from_id
from .forms import UploadImageForm
from .view_helpers import upload_image_file
from .models import GeoImage


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class ImageUploadView(View):
    """Allow users (typically an asset) to upload an image with a location."""

    @mission_open_required
    def post(self, request, mission_user):
        """Handle image upload."""
        form = UploadImageForm(request.POST, request.FILES)
        if form.is_valid():
            latitude = request.POST.get('latitude')
            longitude = request.POST.get('longitude')
            try:
                point = Point(float(longitude), float(latitude))
            except (ValueError, TypeError):
                return HttpResponseBadRequest('Invalid lat/long')
            upload_image_file(mission_user, form.cleaned_data['description'], point, form.cleaned_data['file'])
            return HttpResponseRedirect(f'/mission/{mission_user.mission.pk}/map/')
        return HttpResponseBadRequest()


@method_decorator(login_required, name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class MissionImageListView(View):
    """Current images from one mission."""

    def get(self, request, mission_user, important_only=False):
        """Optionally limit the result to priority images."""
        images = GeoImage.all_current(mission_user.mission)
        if important_only:
            images = images.exclude(priority=False)
        return to_geojson(GeoImage, images)


@method_decorator(cross_mission_read, name="dispatch")
class ImagesListUserView(View):
    """Current images across visible missions."""

    def get(self, request, current_only, important_only=False):
        """Return images from the user's missions within the token's organization scope."""
        images = GeoImage.all_current_user(request.user, current_only=current_only)
        images = restrict_to_token_organization(request, images)
        if important_only:
            images = images.filter(priority=True)
        return to_geojson(GeoImage, images)


@method_decorator(login_required, name="dispatch")
@method_decorator(image_from_id, name="dispatch")
@method_decorator(data_get_mission_id(arg_name='image'), name="dispatch")
@method_decorator(mission_is_member_no_variable, name="dispatch")
class ImageFileView(View):
    """Serve the original image or its thumbnail."""

    def get(self, request, image, thumbnail=False):
        """Use the original file format for both downloads."""
        directory = 'thumbnail' if thumbnail else 'full'
        prefix = 'thumbnail' if thumbnail else 'original'
        return FileResponse(open(f'images/{directory}/{image.pk}.data', 'rb'), filename=f'{prefix}-{image.pk}.{image.original_format}')


@method_decorator(login_required, name="dispatch")
@method_decorator(image_from_id, name="dispatch")
@method_decorator(data_get_mission_id(arg_name='image'), name="dispatch")
@method_decorator(mission_is_member, name="dispatch")
class ImagePriorityView(View):
    """Set or unset the priority flag on an image via PATCH."""

    @mission_open_required
    def patch(self, request, image, mission_user):
        """Update image priority from JSON body {"priority": true/false}."""
        try:
            body = json.loads(request.body)
        except ValueError:
            return HttpResponseBadRequest('Expected JSON body with {"priority": true/false}')
        priority = body.get('priority')
        if not isinstance(priority, bool):
            return HttpResponseBadRequest('priority must be a boolean')
        image.priority = priority
        image.save()
        timeline_record_image_priority_changed(mission_user.mission, mission_user.user, image)
        return HttpResponse("Done")
