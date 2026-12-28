"""
URLs for API token management.
"""

from django.urls import re_path

from . import views


urlpatterns = [
    re_path(r"^tokens/current/$", views.TokenInfoView.as_view(), name="token_info"),
    re_path(r"^tokens/(?P<token_id>\d+)/rotate/$", views.TokenRotateView.as_view(), name="token_rotate"),
    re_path(r"^tokens/settings/$", views.TokenSettingsView.as_view(), name="token_settings"),
    re_path(r"^tokens/revoke-all/$", views.TokenRevokeAllView.as_view(), name="token_revoke_all"),
    re_path(r'^tokens/$', views.TokenListView.as_view(), name='token_list'),
    re_path(r'^tokens/(?P<token_id>\d+)/revoke/$', views.TokenRevokeView.as_view(), name='token_revoke'),
]
