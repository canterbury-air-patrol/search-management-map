"""
Admin registration for API tokens.
"""

from django.contrib import admin, messages

from .models import APIToken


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

    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)
            return
        changed = [name for name in form.changed_data if name in self.editable_fields]
        if changed:
            obj.save(update_fields=changed)

    @admin.action(description='Revoke selected tokens', permissions=['change'])
    def revoke_tokens(self, request, queryset):
        """
        Revoke the selected tokens.
        """
        count = queryset.update(revoked=True)
        self.message_user(request, f'Revoked {count} token(s).', messages.SUCCESS)
