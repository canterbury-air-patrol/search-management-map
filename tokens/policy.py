"""Validate deployment token lifetimes at settings load time."""

from django.core.exceptions import ImproperlyConfigured


def lifetime_days(environment):
    """Read optional whole-day bounds, failing early on unsafe settings."""
    def read(name):
        raw = environment.get(name)
        if raw is None:
            return None
        if not raw.isascii() or not raw.isdecimal():
            raise ImproperlyConfigured(f'{name} must contain only ASCII digits')
        try:
            days = int(raw)
        except ValueError as exc:
            raise ImproperlyConfigured(f'{name} must be an integer') from exc
        if not 1 <= days <= 36500:
            raise ImproperlyConfigured(f'{name} must be between 1 and 36500 days')
        return days

    default = read('TOKEN_DEFAULT_DAYS')
    maximum = read('TOKEN_MAX_DAYS')
    if default and maximum and default > maximum:
        raise ImproperlyConfigured('TOKEN_DEFAULT_DAYS exceeds TOKEN_MAX_DAYS')
    return default, maximum
