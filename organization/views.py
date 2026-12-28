from django.http import HttpResponseBadRequest, HttpResponseForbidden, JsonResponse, HttpResponse
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View

from assets.models import Asset
from tokens.helpers import (
    SAFE_METHODS,
    asset_list_forbidden_response,
    organization_list_forbidden_response,
    restrict_assets_to_token_scope,
    get_api_token,
    token_auth_allowed,
)

from .decorators import asset_is_owner
from .models import Organization, OrganizationMember, OrganizationAsset
from .decorators import organization_is_admin, organization_assets_admin, organization_is_radio_operator, get_target_user


def active_organizations(request):
    """Apply the same visibility filter to organization lists and lookups."""
    organizations = Organization.objects.filter(deleted__isnull=True)
    token = get_api_token(request)
    if token is not None and token.organization_id is not None:
        organizations = organizations.filter(pk=token.organization_id)
    return organizations


@method_decorator(login_required, name="dispatch")
class OrganizationReadView(View):
    """Apply scope checks to all read methods without opting writes into token auth."""
    forbidden_response = staticmethod(organization_list_forbidden_response)

    def dispatch(self, request, *args, **kwargs):
        if request.method in SAFE_METHODS:
            forbidden = self.forbidden_response(request)
            if forbidden is not None:
                return forbidden
            if 'organization_id' in kwargs:
                kwargs['organization'] = get_object_or_404(active_organizations(request), pk=kwargs.pop('organization_id'))
        return super().dispatch(request, *args, **kwargs)

    @token_auth_allowed
    def head(self, request, *args, **kwargs):
        return self.get(request, *args, **kwargs)

    @token_auth_allowed
    def options(self, request, *args, **kwargs):
        return super().options(request, *args, **kwargs)


@method_decorator(token_auth_allowed, name='get')
class OrganizationView(OrganizationReadView):
    """
    View for all organizations
    """
    def as_json(self, request):
        """List active organizations within both the requested and token scope."""
        organizations = active_organizations(request)
        if request.GET.get('only') == 'mine':
            memberships = OrganizationMember.user_current(user=request.user)
            organizations = organizations.filter(pk__in=memberships.values('organization_id'))
        return JsonResponse({'organizations': [org.as_object(request.user) for org in organizations]})

    def get(self, request):
        """
        Show the organizations list
        """
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            return self.as_json(request)
        return render(request, 'organization/list.html')

    def post(self, request):
        """
        Create a new organization
        Organizations must have unique names, the creator is automatically an admin
        """
        organization_name = request.POST.get('name')

        if organization_name is None:
            return HttpResponseBadRequest()

        organizations = Organization.objects.filter(name=organization_name)
        if len(organizations) > 0:
            return HttpResponseForbidden()

        organization = Organization(name=organization_name, creator=request.user)
        organization.save()
        OrganizationMember(organization=organization, user=request.user, added_by=request.user, role='A').save()

        return JsonResponse(organization.as_object(request.user))


@method_decorator(token_auth_allowed, name='get')
class OrganizationDetailView(OrganizationReadView):
    def get(self, request, organization):
        if "application/json" in request.META.get('HTTP_ACCEPT', ''):
            organization_data = organization.as_object(request.user)
            organization_assets = OrganizationAsset.objects.filter(organization=organization, removed__isnull=True)
            organization_data['assets'] = [oa.as_object(org=False) for oa in organization_assets]
            organization_members = OrganizationMember.objects.filter(organization=organization, removed__isnull=True)
            organization_data['members'] = [om.as_object(org=False) for om in organization_members]
            return JsonResponse(organization_data)
        return render(request, 'organization/details.html', {'organization': organization})


@method_decorator(login_required, name="dispatch")
@method_decorator(get_target_user, name="dispatch")
@method_decorator(organization_is_admin, name="dispatch")
class OrganizationUserView(View):
    """
    View/Control the role of a user in this organization
    """
    def as_json(self, request, om):
        return JsonResponse(om.as_object(request.user))

    def get(self, request, organization_member, target_user):
        om = get_object_or_404(OrganizationMember, organization=organization_member.organization, user=target_user, removed__isnull=True)
        return self.as_json(request, om)

    def post(self, request, organization_member, target_user):
        # Create/modify the membership
        role = request.POST.get('role')
        if role is not None and not OrganizationMember.is_valid_role(role):
            return HttpResponseBadRequest("Invalid organization role")

        try:
            om = OrganizationMember.objects.get(organization=organization_member.organization, user=target_user, removed__isnull=True)
        except ObjectDoesNotExist:
            om = OrganizationMember(organization=organization_member.organization, user=target_user, added_by=request.user)
            om.save()
        if role is not None:
            if role != 'A' and om.is_only_active_admin():
                return HttpResponseForbidden("Cannot remove the last organization admin")
            om.role = role
            om.save()
        return JsonResponse(om.as_object(request.user))

    def delete(self, request, organization_member, target_user):
        om = get_object_or_404(OrganizationMember, organization=organization_member.organization, user=target_user, removed__isnull=True)
        if om.is_only_active_admin():
            return HttpResponseForbidden("Cannot remove the last organization admin")
        om.removed = timezone.now()
        om.removed_by = organization_member.user
        om.save()
        return HttpResponse('')


@method_decorator(token_auth_allowed, name='get')
class OrganizationAssetsView(OrganizationReadView):
    """
    All assets visible to the current user via their org memberships.
    """
    forbidden_response = staticmethod(asset_list_forbidden_response)

    def get(self, request):
        """Return assets from all orgs where the user has a recorder/operator/admin role."""
        org_ids = OrganizationMember.user_current(request.user).filter(
            role__in=['A', 'R', 'b'],
        ).values_list('organization', flat=True)
        asset_ids = OrganizationAsset.objects.filter(
            organization__in=org_ids,
            removed__isnull=True,
        ).values_list('asset', flat=True)
        assets = restrict_assets_to_token_scope(request, Asset.objects.filter(pk__in=asset_ids).order_by('name'))
        return JsonResponse({'assets': [a.as_object() for a in assets]})


@method_decorator(token_auth_allowed, name='get')
class OrganizationAssetListView(OrganizationReadView):
    """Organization link metadata requires organization scope."""

    def get(self, request, organization):
        links = OrganizationAsset.objects.filter(organization=organization, removed__isnull=True)
        return JsonResponse({'assets': [link.as_object() for link in links]})


@method_decorator(login_required, name="dispatch")
@method_decorator(organization_assets_admin, name="dispatch")
@method_decorator(asset_is_owner, name="dispatch")
class OrganizationAssetView(View):
    def post(self, request, organization_member, asset):
        try:
            oa = OrganizationAsset.objects.get(organization=organization_member.organization, asset=asset)
        except ObjectDoesNotExist:
            oa = OrganizationAsset(organization=organization_member.organization, asset=asset, added_by=request.user)
            oa.save()
        return JsonResponse(oa.as_object())

    def delete(self, request, organization_member, asset):
        oa = get_object_or_404(OrganizationAsset, organization=organization_member.organization, asset=asset, removed__isnull=True)
        oa.removed = timezone.now()
        oa.removed_by = request.user
        oa.save()
        return HttpResponse('')


@method_decorator(login_required, name="dispatch")
@method_decorator(organization_is_admin, name="dispatch")
class OrganizationNotMembersView(View):
    """Candidates for organization membership."""

    def get(self, request, organization_member):
        """
        Get all users who aren't currently in this organization
        """
        users = get_user_model().objects.exclude(pk__in=[OrganizationMember.objects.filter(removed__isnull=True, organization=organization_member.organization).values_list('user')])
        return JsonResponse({
            'users': [{'username': user.username, 'id': user.pk} for user in users]
        })


@method_decorator(login_required, name="dispatch")
@method_decorator(organization_is_radio_operator, name="dispatch")
class OrganizationRadioOperatorView(View):
    """Radio operator workspace for an organization."""

    def get(self, request, organization_member):
        """
        Present the Radio Operator screen
        """
        return render(request, 'organization/radio-operator.html', {'organization': organization_member.organization})
