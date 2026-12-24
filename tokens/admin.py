"""
Admin registration for API tokens.
"""

from django.contrib import admin, messages
from django.db import transaction

from .lifecycle import revoke
from .models import APIToken, TokenEvent


@admin.register(APIToken)
class APITokenAdmin(admin.ModelAdmin):
    """
    Admin for inspecting, renaming and revoking API tokens.

    Tokens cannot be added here: the raw secret is only available when a
    token is generated, and the admin has no way to show it.

    Only the name can be edited. Changing the scope or permissions would
    give the token's holder access its owner never asked for, so those are
    read-only. Revocation uses the revoke action rather than the form, and
    saving the form writes only the fields it changed, so a form loaded
    before a revocation cannot reactivate the token.
    """
    list_display = ('name', 'prefix', 'owner', 'scope_type', 'can_read', 'can_write', 'can_admin', 'expires', 'revoked')
    list_filter = ('scope_type', 'revoked', 'can_write', 'can_admin')
    search_fields = ('name', 'prefix', 'owner__username')
    actions = ('revoke_tokens',)

    editable_fields = ('name',)

    def get_readonly_fields(self, request, obj=None):
        return [
            field.name for field in self.model._meta.concrete_fields
            if field.name not in self.editable_fields and not field.primary_key
        ]

    def has_add_permission(self, request):
        return False

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)
            return
        changed = [name for name in form.changed_data if name in self.editable_fields]
        if changed:
            current = APIToken.objects.select_for_update().get(pk=obj.pk)
            if current.name != obj.name:
                obj.save(update_fields=changed)
                TokenEvent.record(obj, request.user, 'renamed', previous=current.name, name=obj.name)

    @admin.action(description='Revoke selected tokens', permissions=['change'])
    def revoke_tokens(self, request, queryset):
        """
        Revoke the selected tokens.
        """
        count = revoke(queryset, request.user)
        self.message_user(request, f'Revoked {count} token(s).', messages.SUCCESS)


@admin.register(TokenEvent)
class TokenEventAdmin(admin.ModelAdmin):
    """Django staff with view_tokenevent permission can inspect history."""

    list_display = ('timestamp', 'action', 'token_id', 'owner_id', 'actor_id')
    list_filter = ('action',)
    ordering = ('-timestamp', '-pk')

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm('tokens.view_tokenevent')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
