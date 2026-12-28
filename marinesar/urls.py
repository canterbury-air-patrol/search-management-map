"""
Urls for Marine SAR tools

These are linked at /mission/(id)/sar/marine/
"""
from django.urls import re_path
from . import views

urlpatterns = [
    re_path(r'^mission/(?P<mission_id>\d+)/sar/marine/vectors/$', views.MarineWorksheetView.as_view(), {'template': 'marinesar_vectors.html'}, name='marine_vectors'),
    re_path(r'^mission/(?P<mission_id>\d+)/sar/marine/vectors/create/$', views.MarineVectorCreateView.as_view(), name='marine_vectors_create'),
    re_path(r'^sar/marine/vectors/(?P<tdv_id>\d+)/$', views.MarineVectorDetailView.as_view(), name='marine_vector'),
    re_path(r'^mission/(?P<mission_id>\d+)/sar/marine/vectors/current/$', views.MarineVectorsAllView.as_view(), name='marine_vectors_all'),
    re_path(r'^mission/(?P<mission_id>\d+)/sar/marine/sac/$', views.MarineWorksheetView.as_view(), {'template': 'marinesar_sac.html'}, name='marine_sac'),

    re_path(r'^mission/all/sar/marine/vectors/current/$', views.MarineVectorsAllUserView.as_view(), {'current_only': False}),
    re_path(r'^mission/current/sar/marine/vectors/current/$', views.MarineVectorsAllUserView.as_view(), {'current_only': True}),
]
