"""
URLs for images

This is mapped in at the top level
"""

from django.urls import re_path
from . import views

urlpatterns = [
    re_path(r'^mission/(?P<mission_id>\d+)/image/upload/$', views.ImageUploadView.as_view(), name='image_upload'),
    re_path(r'^mission/(?P<mission_id>\d+)/image/list/all/$', views.MissionImageListView.as_view(), name='images_list_all'),
    re_path(r'^mission/(?P<mission_id>\d+)/image/list/important/$', views.MissionImageListView.as_view(), {'important_only': True}, name='images_list_important'),
    re_path(r'^image/(?P<image_id>\d+)/full/$', views.ImageFileView.as_view(), name='image_get_full'),
    re_path(r'^image/(?P<image_id>\d+)/thumbnail/$', views.ImageFileView.as_view(), {'thumbnail': True}, name='image_get_thumbnail'),
    re_path(r'^image/(?P<image_id>\d+)/priority/$', views.ImagePriorityView.as_view(), name='image_priority'),

    re_path(r'^mission/all/image/list/all/$', views.ImagesListUserView.as_view(), {'current_only': False}),
    re_path(r'^mission/all/image/list/important/$', views.ImagesListUserView.as_view(), {'important_only': True, 'current_only': False}),
    re_path(r'^mission/current/image/list/all/$', views.ImagesListUserView.as_view(), {'current_only': True}),
    re_path(r'^mission/current/image/list/important/$', views.ImagesListUserView.as_view(), {'important_only': True, 'current_only': True}),
]
