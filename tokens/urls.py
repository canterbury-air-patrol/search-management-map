"""
URLs for API token management.
"""

from django.urls import re_path

from . import views


urlpatterns = [
    re_path(r"^tokens/current/$", views.token_info, name="token_info"),
    re_path(r"^tokens/(?P<token_id>\d+)/rotate/$", views.token_rotate, name="token_rotate"),
    re_path(r"^tokens/settings/$", views.token_settings, name="token_settings"),
    re_path(r"^tokens/revoke-all/$", views.token_revoke_all, name="token_revoke_all"),
    re_path(r'^tokens/$', views.token_list, name='token_list'),
    re_path(r'^tokens/(?P<token_id>\d+)/revoke/$', views.token_revoke, name='token_revoke'),
]
