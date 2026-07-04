"""Shared request parsing for API views."""

import json


def request_data(request):
    """Keep parser exceptions out of client-facing validation messages."""
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body)
        except (ValueError, RecursionError):
            return None, 'Invalid JSON'
        if not isinstance(data, dict):
            return None, 'Expected a JSON object'
        return data, None
    return request.POST, None
