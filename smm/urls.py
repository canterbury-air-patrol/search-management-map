"""smm URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/stable/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, re_path, include

from . import api_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('django.contrib.auth.urls')),
    re_path(r'^api/users/$', api_views.user_create, name='api_user_create'),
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
