"""Root URL configuration for Search Management Map."""
from django.contrib import admin
from django.urls import path, re_path, include

from . import api_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('django.contrib.auth.urls')),
    re_path(r'^api/users/$', api_views.UserCreateView.as_view(), name='api_user_create'),
    re_path(r'', include('assets.urls')),
    re_path(r'', include('search.urls')),
    re_path(r'', include('data.urls')),
    re_path(r'', include('images.urls')),
    re_path(r'', include('mission.urls')),
    re_path(r'', include('marinesar.urls')),
    re_path(r'', include('map.urls')),
    re_path(r'', include('organization.urls')),
    re_path(r'', include('tokens.urls')),
    path('icons/', include('icons.urls')),
]
