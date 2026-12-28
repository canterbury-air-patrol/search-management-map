"""
Urls for search management

These are linked at /search/
"""
from django.urls import re_path
from . import views

urlpatterns = [
    re_path(r'^mission/(?P<mission_id>\d+)/search/notstarted/$', views.MissionSearchListView.as_view(), {'started': False, 'finished': False}, name='search_notstarted'),
    re_path(r'^mission/(?P<mission_id>\d+)/search/notstarted/kml/$', views.MissionSearchListView.as_view(kml=True), {'started': False, 'finished': False}, name='search_notstarted_kml'),
    re_path(r'^mission/(?P<mission_id>\d+)/search/inprogress/$', views.MissionSearchListView.as_view(), {'started': True, 'finished': False}, name='search_inprogress'),
    re_path(r'^mission/(?P<mission_id>\d+)/search/inprogress/kml/$', views.MissionSearchListView.as_view(kml=True), {'started': True, 'finished': False}, name='search_inprogress_kml'),
    re_path(r'^mission/(?P<mission_id>\d+)/search/completed/$', views.MissionSearchListView.as_view(), {'started': True, 'finished': True}, name='search_completed'),
    re_path(r'^mission/(?P<mission_id>\d+)/search/completed/kml/$', views.MissionSearchListView.as_view(kml=True), {'started': True, 'finished': True}, name='search_completed_kml'),
    re_path(r'^search/(?P<search_id>\d+)/$', views.SearchView.as_view(), name='search_view'),
    re_path(r'^search/(?P<search_id>\d+)/queue/$', views.SearchQueueView.as_view(), name='search_queue'),
    re_path(r'^search/(?P<search_id>\d+)/begin/$', views.SearchBeginView.as_view(), name='search_begin'),
    re_path(r'^search/(?P<search_id>\d+)/finished/$', views.SearchFinishedView.as_view(), name='search_finished'),
    re_path(r'^search/(?P<search_id>\d+)/abandon/$', views.SearchAbandonView.as_view(), name='search_abandon'),
    re_path(r'^search/sector/create/$', views.SectorSearchCreateView.as_view(), name='sector_search_create'),
    re_path(r'^search/expandingbox/create/$', views.ExpandingBoxSearchCreateView.as_view(), name='expanding_box_search_create'),
    re_path(r'^search/trackline/create/$', views.TrackLineSearchCreateView.as_view(), name='track_line_search_create'),
    re_path(r'^search/shoreline/create/$', views.ShoreLineSearchCreateView.as_view(), name='shore_line_search_create'),
    re_path(r'^search/creepingline/create/track/$', views.TrackCreepingLineSearchCreateView.as_view(), name='track_creeping_line_search_create'),
    re_path(r'^search/creepingline/create/polygon/$', views.PolygonCreepingLineSearchCreateView.as_view(), name='polygon_creeping_line_search_create'),
    re_path(r'^search/find/closest/$', views.FindNextSearchView.as_view(), name='find_next_search'),
    re_path(r'^assets/(?P<asset_id>\d+)/mission/$', views.AssetMissionView.as_view(), name='asset_mission_view'),

    re_path(r'^mission/all/search/notstarted/$', views.UserSearchListView.as_view(), {'started': False, 'finished': False, 'current_only': False}),
    re_path(r'^mission/all/search/inprogress/$', views.UserSearchListView.as_view(), {'started': True, 'finished': False, 'current_only': False}),
    re_path(r'^mission/all/search/completed/$', views.UserSearchListView.as_view(), {'started': True, 'finished': True, 'current_only': False}),
    re_path(r'^mission/current/search/notstarted/$', views.UserSearchListView.as_view(), {'started': False, 'finished': False, 'current_only': True}),
    re_path(r'^mission/current/search/inprogress/$', views.UserSearchListView.as_view(), {'started': True, 'finished': False, 'current_only': True}),
    re_path(r'^mission/current/search/completed/$', views.UserSearchListView.as_view(), {'started': True, 'finished': True, 'current_only': True}),
]
