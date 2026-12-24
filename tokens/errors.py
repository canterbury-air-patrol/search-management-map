"""Stable JSON errors for API callers without copying HTML or exception text."""

import json
import re

from django.http import JsonResponse


ERRORS = {
    400: ('bad_request', 'Check the request fields.'),
    401: ('unauthorized', 'Authentication failed.'),
    403: ('forbidden', 'Access denied.'),
    404: ('not_found', 'Resource not found.'),
    405: ('method_not_allowed', 'Method not allowed.'),
    409: ('conflict', 'Request conflicts with an existing record.'),
    410: ('gone', 'Resource no longer available.'),
    429: ('rate_limited', 'Too many requests.'),
}


def api_error(response):
    """Retain legacy validation fields and protocol headers such as Allow."""
    status = getattr(response, 'status_code', 200)
    if status < 400:
        return response
    code, message = ERRORS.get(status, ('server_error', 'Server error.') if status >= 500 else ('request_error', 'Request failed.'))
    data = {}
    if isinstance(response, JsonResponse) and status < 500:
        original = json.loads(response.content)
        if isinstance(original, dict):
            if isinstance(original.get('error'), str):
                data['error'] = message = original['error']
            if isinstance(original.get('message'), str):
                message = original['message']
            if 'errors' in original:
                data['errors'] = original['errors']
    data.update(code=code, message=message)
    data.setdefault('error', message)
    response.content = re.sub(r'smm_[a-fA-F0-9]{64}', '[redacted]', json.dumps(data))
    del response['Content-Length']
    response['Content-Type'] = 'application/json'
    response['Cache-Control'] = 'no-store'
    return response
