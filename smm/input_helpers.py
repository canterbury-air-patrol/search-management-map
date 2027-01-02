"""Parse user supplied values, so that bad ones get a 400 response rather than a 500."""

import math
from functools import wraps

from django.contrib.gis.geos import Point
from django.http import HttpResponseBadRequest


class InvalidInput(ValueError):
    """A request value is missing or unusable. The message is shown to the client."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def invalid_input_response(func):
    """
    Turn InvalidInput into a 400 response
    """
    @wraps(func)
    def wrapper_invalid_input(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except InvalidInput as error:
            return HttpResponseBadRequest(error.message, content_type='text/plain')
    return wrapper_invalid_input


def get_required(data, name):
    """
    Get a value that must be present, it may be blank
    """
    value = data.get(name)
    if value is None:
        raise InvalidInput(f"{name} is required")
    return value


def _check_range(name, value, minimum, maximum):
    if minimum is not None and value < minimum:
        raise InvalidInput(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise InvalidInput(f"{name} must be at most {maximum}")
    return value


def get_float(data, name, minimum=None, maximum=None):
    """
    Get a required finite number
    """
    try:
        value = float(get_required(data, name))
    except InvalidInput:
        raise
    except (TypeError, ValueError) as error:
        raise InvalidInput(f"{name} must be a number") from error
    if not math.isfinite(value):
        raise InvalidInput(f"{name} must be a number")
    return _check_range(name, value, minimum, maximum)


def get_int(data, name, minimum=None, maximum=None):
    """
    Get a required whole number
    """
    try:
        value = int(get_required(data, name))
    except InvalidInput:
        raise
    except (TypeError, ValueError) as error:
        raise InvalidInput(f"{name} must be a whole number") from error
    return _check_range(name, value, minimum, maximum)


def get_id(data, name):
    """
    Get an object id, or None when it is missing so that the lookup finds nothing
    """
    return None if data.get(name) is None else get_int(data, name)


def get_point(data, lat_name, lng_name):
    """
    Get a required position

    Longitudes beyond 180 are allowed, the map produces them when it is
    scrolled across the antimeridian.
    """
    lat = get_float(data, lat_name, minimum=-90, maximum=90)
    return Point(get_float(data, lng_name), lat)
