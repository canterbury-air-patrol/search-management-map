"""
Urls for data

These are linked in at /data/
"""

from django.urls import re_path
from . import views

urlpatterns = [
    re_path(r'^mission/(?P<mission_id>\d+)/data/assets/positions/latest/$', views.AssetsPositionLatestView.as_view(), name='assets_position_latest'),
    re_path(r'^data/assets/(?P<asset_id>\d+)/position/add/$', views.AssetRecordPositionView.as_view(), name='asset_record_position'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/assets/(?P<asset_id>\d+)/position/history/$', views.AssetPositionHistoryMissionView.as_view(), name='asset_position_history'),

    re_path(r'^mission/(?P<mission_id>\d+)/data/users/positions/latest/$', views.UsersPositionLatestView.as_view(), name='users_position_latest'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/user/(?P<user>.*)/position/add/$', views.UserRecordPositionView.as_view(), name='user_position_record'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/user/(?P<user>.*)/position/history/$', views.UserPositionHistoryMissionView.as_view(), name='user_position_history'),

    re_path(r'^mission/(?P<mission_id>\d+)/data/pois/current/$', views.MissionGeoListView.as_view(), {'geo_type': 'poi'}),
    re_path(r'^mission/(?P<mission_id>\d+)/data/pois/current/kml/$', views.MissionGeoListView.as_view(), {'geo_type': 'poi', 'kml': True}, name='point_labels_all_kml'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/pois/create/$', views.GeoCreateView.as_view(), {'geo_type': 'poi'}, name='point_label_create'),
    re_path(r'^data/pois/(?P<geo_id>\d+)/replace/$', views.GeoReplaceView.as_view(), {'geo_type': 'poi'}, name='point_label_replace'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/userpolygons/current/$', views.MissionGeoListView.as_view(), {'geo_type': 'polygon'}),
    re_path(r'^mission/(?P<mission_id>\d+)/data/userpolygons/current/kml/$', views.MissionGeoListView.as_view(), {'geo_type': 'polygon', 'kml': True}, name='user_polygons_all_kml'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/userpolygons/create/$', views.GeoCreateView.as_view(), {'geo_type': 'polygon'}, name='user_polygon_create'),
    re_path(r'^data/userpolygons/(?P<geo_id>\d+)/replace/$', views.GeoReplaceView.as_view(), {'geo_type': 'polygon'}, name='user_polygon_replace'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/userlines/current/$', views.MissionGeoListView.as_view(), {'geo_type': 'line'}),
    re_path(r'^mission/(?P<mission_id>\d+)/data/userlines/current/kml/$', views.MissionGeoListView.as_view(), {'geo_type': 'line', 'kml': True}, name='user_lines_all_kml'),
    re_path(r'^mission/(?P<mission_id>\d+)/data/userlines/create/$', views.GeoCreateView.as_view(), {'geo_type': 'line'}, name='user_line_create'),
    re_path(r'^data/userlines/(?P<geo_id>\d+)/replace/$', views.GeoReplaceView.as_view(), {'geo_type': 'line'}, name='user_line_replace'),

    re_path(r'^data/usergeo/(?P<geo_id>\d+)/$', views.GeoDataView.as_view()),

    re_path(r'^mission/(?P<mission_id>\d+)/data/assets/typhoon/upload/$', views.TyphoonUploadView.as_view(), name='upload_typhoonh_data'),

    re_path(r'^mission/all/data/assets/positions/latest/$', views.AssetsPositionLatestUserView.as_view(), {'current_only': False}),
    re_path(r'^mission/all/data/assets/(?P<asset_id>\d+)/position/history/$', views.AssetPositionHistoryUserView.as_view(), {'current_only': False}),
    re_path(r'^mission/all/data/users/positions/latest/$', views.UsersPositionLatestUserView.as_view(), {'current_only': False}),
    re_path(r'^mission/all/data/users/(?P<user>.*)/position/history/$', views.UserPositionHistoryUserView.as_view(), {'current_only': False}),
    re_path(r'^mission/all/data/pois/current/$', views.UserGeoListView.as_view(), {'geo_type': 'poi'}),
    re_path(r'^mission/all/data/userpolygons/current/$', views.UserGeoListView.as_view(), {'geo_type': 'polygon'}),
    re_path(r'^mission/all/data/userlines/current/$', views.UserGeoListView.as_view(), {'geo_type': 'line'}),

    re_path(r'^mission/current/data/assets/positions/latest/$', views.AssetsPositionLatestUserView.as_view(), {'current_only': True}),
    re_path(r'^mission/current/data/assets/(?P<asset_id>\d+)/position/history/$', views.AssetPositionHistoryUserView.as_view(), {'current_only': True}),
    re_path(r'^mission/current/data/users/positions/latest/$', views.UsersPositionLatestUserView.as_view(), {'current_only': True}),
    re_path(r'^mission/current/data/users/(?P<user>.*)/position/history/$', views.UserPositionHistoryUserView.as_view(), {'current_only': True}),
    re_path(r'^mission/current/data/pois/current/$', views.UserGeoListView.as_view(), {'current_only': True, 'geo_type': 'poi'}),
    re_path(r'^mission/current/data/userpolygons/current/$', views.UserGeoListView.as_view(), {'current_only': True, 'geo_type': 'polygon'}),
    re_path(r'^mission/current/data/userlines/current/$', views.UserGeoListView.as_view(), {'current_only': True, 'geo_type': 'line'}),
]
