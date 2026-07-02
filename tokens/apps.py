"""
Django app configuration for API tokens.
"""

from django.apps import AppConfig


class TokensConfig(AppConfig):
    """
    Application configuration for the tokens app.
    """
    default_auto_field = 'django.db.models.AutoField'
    name = 'tokens'
