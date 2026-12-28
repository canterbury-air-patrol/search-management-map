"""
Small API endpoints owned by the core SMM project.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, connection, transaction
from django.http import HttpResponseForbidden, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_POST

from smm.api_helpers import request_data
from tokens.helpers import get_api_token, token_auth_allowed, token_forbidden_response


def _user_create_forbidden_response(request):
    """
    Return 403 unless this request may create users.
    """
    if get_api_token(request) is not None:
        forbidden = token_forbidden_response(request, admin=True)
        if forbidden is not None:
            return forbidden

    if not request.user.is_superuser:
        return HttpResponseForbidden()

    return None


class UserCreateForm(UserCreationForm):
    """Apply Django's user creation rules and allow only regular profile fields."""

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ('username', 'email', 'first_name', 'last_name')


def _user_form(request):
    """Accept a single password or the admin's confirmation pair."""
    data, error = request_data(request)
    if error:
        return None, error

    if 'password1' not in data and 'password2' not in data and 'password' in data:
        data = data.copy()
        data['password1'] = data['password2'] = data['password']

    for field in UserCreateForm.base_fields:
        value = data.get(field, '')
        if not isinstance(value, str) or any('\ud800' <= char <= '\udfff' for char in value):
            return None, f'Invalid {field}'
    return UserCreateForm(data), None


@method_decorator(token_auth_allowed, name="dispatch")
@method_decorator(require_POST, name="dispatch")
@method_decorator(login_required, name="dispatch")
class UserCreateView(View):
    """Administrative user creation."""

    def post(self, request):
        """Create a regular user through the admin replacement API."""
        forbidden = _user_create_forbidden_response(request)
        if forbidden is not None:
            return forbidden

        form, error = _user_form(request)
        if error:
            return JsonResponse({'error': error}, status=400)
        if not form.is_valid():
            return JsonResponse({'errors': form.errors}, status=400)

        username = form.cleaned_data['username']
        users = get_user_model().objects
        try:
            with transaction.atomic():
                # There is no row to lock yet. Match PostgreSQL's UPPER() for
                # Django's iexact lookup, then recheck after any competing commit.
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended('smm.user:' || UPPER(%s), 0))",
                        [username],
                    )
                if users.filter(username__iexact=username).exists():
                    return JsonResponse({'error': 'username already exists'}, status=400)
                user = form.save()
        except IntegrityError:
            # Writers outside this API may still hit the exact-name constraint.
            if users.filter(username=username).exists():
                return JsonResponse({'error': 'username already exists'}, status=400)
            raise
        return JsonResponse({'id': user.pk, 'username': user.username}, status=201)
