# API token endpoint reference

Except for `GET /tokens/current/`, each operation accepts a signed-in session with normal CSRF checks.
The scope column describes the additional option of using a token in
`Authorization: Bearer <secret>` or `X-API-Key: <secret>`. A token acts as its owner.
[Sign in and use `POST /tokens/`](../README.md#api-tokens) to grant only the required flags.

- GET requires `can_read` except on `/tokens/current/`, which also accepts write-only credentials. POST, PATCH and DELETE require `can_write`.
  **Admin** adds `can_admin` to the indicated method. Extra flags are cumulative.
- **Both** means GET returns HTML by default and JSON with `Accept: application/json`.
  Permissions apply to both. Use the listed methods for application operations.
  Django class views generally also provide HEAD for GET and OPTIONS for discovery.
  Both require read permission with a token. The asset status view opts in by
  method, so its implicit HEAD and OPTIONS are session-only.
- **KML** also allows GET and HEAD with `?token=<secret>` on exactly six paths.
  Use a matching `mission` token with read alone and expiry within seven days
  of creation. Redact URLs in logs. Header clients follow the table's usual scopes.
- Bearer takes precedence over X-API-Key, then the URL parameter. An invalid,
  empty, expired or revoked credential returns 401 with a Bearer challenge,
  even alongside a session. A valid token on a session-only route, disallowed
  transport or missing flag normally gives 403. Scope and owner checks may give
  403 or hide a resource with 404. Collections can return fewer rows.
  A method rejected by a view can give 405 after authentication. Middleware
  may reject it first with 403.

## Scope key

| Scope | Accepted values and limits |
|---|---|
| Any | Any of the seven scopes |
| Organization | `global`, `all_orgs` or matching `org` |
| Mission | `global`, `all_orgs`, linked `org`, `all_missions` or matching `mission`. Requires mission membership directly or through an active organization. Use the resource's mission when the URL omits it. |
| Asset | `global`, `all_assets`, matching `asset`, or `org` with an active asset link. `all_orgs` requires a link to some active organization. |
| Aggregate | `global`, `all_orgs` or `all_missions`. Results are limited to missions visible through the owner's memberships. |
| Catalog | `global`, `all_orgs` or unqualified `all_assets`. Requires a superuser or current admin of an active organization. |

For `all_missions` or `all_assets` with an organization qualifier, only active
links to that organization count, including in aggregate results. A single
`org` cannot use aggregate routes. An operator is the asset owner or a
radio operator in a linked organization (role A or R). A recorder is the owner or an
authorized recorder in a linked organization (role A or b). Command rights require mission admin or
operator rights. **Open** requires an unclosed mission.

Replace `{id}` and other braced parameters with the corresponding identifier.
Choose one literal alternative in square brackets. For example,
`/mission/[all,current]/assets/` covers two URLs.

## Assets and accounts

| Path | Methods | Scope | Owner requirements and variants |
|---|---|---|---|
| `/api/users/` | POST | `global` | Superuser, admin flag |
| `/assets/[types,assettypes]/` | GET | Any | Both |
| `/assets/status/values/` | GET | Any | JSON |
| `/mission/asset/status/values/` | GET | Any | Both |
| `/assets/[types,assettypes]/` | POST | Catalog | Create type |
| `/assets/status/values/` | POST | Catalog | Create asset status value |
| `/mission/asset/status/values/` | POST | Catalog | Create assignment status value |
| `/assets/` | GET | Asset | Both, owned assets only |
| `/assets/` | POST | Catalog plus matching org or qualified all_assets | Supply the matching organization for a restricted token. Admin of the specified organization or superuser when linking. Only superusers can choose another owner. |
| `/assets/{asset_id}/` | GET | Asset | Operator, both |
| `/assets/{asset_id}/status/` | GET, POST | Asset | Any authenticated user for GET, recorder for POST |
| `/assets/{asset_id}/mission/` | GET | Asset | Operator |
| `/assets/{asset_id}/command/` | GET, POST | Asset | Operator |
| `/data/assets/{asset_id}/position/add/` | POST | Asset | Recorder. Saves a position only with an active assignment. |

## Organizations

| Path | Methods | Scope | Owner requirements and variants |
|---|---|---|---|
| `/organization/` | GET | Organization | Both, active organizations. Use `?only=mine` for memberships in JSON. |
| `/organization/{organization_id}/` | GET | Organization | Both, active organization |
| `/organization/{organization_id}/assets/` | GET | Organization | Active links |
| `/organization/assets/` | GET | Asset | Current membership with role A, R or b |
| `/organization/{organization_id}/user/{username}/` | GET, POST, DELETE | Organization | Organization admin and admin flag for every method. Preserve the last admin. |
| `/organization/{organization_id}/users/notmember/` | GET | Organization | Organization admin and admin flag |
| `/organization/{organization_id}/assets/{asset_id}/` | POST, DELETE | Organization and Asset | Asset admin and asset owner, admin flag. Both scope checks apply even when adding a link. |
| `/organization/{organization_id}/radio/operator/` | GET | Organization | Radio operator or organization admin, also requires write flag. HTML. |

## Mission management

| Path | Methods | Scope | Owner requirements and variants |
|---|---|---|---|
| `/mission/list/` | GET | Aggregate | JSON. Optional `only=active` or `only=closed`. |
| `/mission/new/` | POST | `global` or unqualified `all_missions` | Send `mission_name` and optional `mission_description` as JSON or form fields. Tokens receive 201 with a `mission` object. The owner becomes mission admin. |
| `/mission/{mission_id}/details/` | GET | Mission | Both |
| `/mission/{mission_id}/map/` | GET | Mission | HTML |
| `/mission/{mission_id}/timeline/` | GET, POST | Mission | Both. POST requires open. |
| `/mission/{mission_id}/timeline/{entry_id}/` | PATCH, DELETE | Mission | Open, manual entry author or mission admin |
| `/mission/{mission_id}/organizations/` | GET, POST | Mission | Both. POST requires open and permission to add organizations. |
| `/mission/{mission_id}/organizations/{organization_id}/` | GET, POST | Mission | Both. POST requires open, mission admin and admin flag. |
| `/mission/{mission_id}/users/` | GET, POST | Mission | Both. POST requires open and permission to add users. |
| `/mission/{mission_id}/users/{user_id}/` | GET, PATCH | Mission | Both. PATCH requires open, mission admin and admin flag, no self-edit. |
| `/mission/{mission_id}/assets/` | GET, POST | Mission | Both. POST requires open and an eligible unassigned asset owned or shared through an organization. |
| `/mission/{mission_id}/assets/{asset_id}/` | DELETE | Mission | Open, mission admin, asset owner or member of an organization linked to the asset |
| `/mission/{mission_id}/assets/{asset_id}/status/` | GET, POST | Mission or Asset | Both. Always requires mission membership and an active assignment. POST requires open and operator. For POST, org and all_orgs must also pass the asset check. |
| `/mission/{mission_id}/assets/command/set/` | GET, POST | Mission | POST requires open and command rights |
| `/mission/{mission_id}/externalreferences/` | GET, POST | Mission | Both. POST requires open. |
| `/mission/{mission_id}/externalreferences/{ext_ref_id}/` | POST, DELETE | Mission | Open |
| `/mission/{mission_id}/close/` | POST | Mission | Mission admin and admin flag |

## Positions, geometry, images and marine search

| Path | Methods | Scope | Owner requirements and variants |
|---|---|---|---|
| `/mission/{mission_id}/data/[assets,users]/positions/latest/` | GET | Mission | Latest positions |
| `/mission/{mission_id}/data/assets/{asset_id}/position/history/` | GET | Mission | Position history |
| `/mission/{mission_id}/data/user/{user}/position/history/` | GET | Mission | Position history |
| `/mission/{mission_id}/data/user/{user}/position/add/` | POST | Mission | Open, own username only |
| `/mission/{mission_id}/data/[pois,userlines,userpolygons]/current/` | GET | Mission | Current geometry |
| `/mission/{mission_id}/data/[pois,userlines,userpolygons]/current/kml/` | GET, HEAD | Mission | KML |
| `/mission/{mission_id}/data/[pois,userlines,userpolygons]/create/` | POST | Mission | Open |
| `/data/[pois,userlines,userpolygons]/{geo_id}/replace/` | POST | Mission | Open, matching geometry type |
| `/data/usergeo/{geo_id}/` | GET, DELETE | Mission | Both |
| `/mission/{mission_id}/data/assets/typhoon/upload/` | GET, POST | Mission | Open, GET form also requires write flag |
| `/mission/{mission_id}/image/upload/` | POST | Mission | Open |
| `/mission/{mission_id}/image/list/[all,important]/` | GET | Mission | Image list |
| `/image/{image_id}/[full,thumbnail]/` | GET | Mission | Image download |
| `/image/{image_id}/priority/` | PATCH | Mission | Open |
| `/mission/{mission_id}/sar/marine/[vectors,sac]/` | GET | Mission | HTML |
| `/mission/{mission_id}/sar/marine/vectors/create/` | GET, POST | Mission | Open for preview and save |
| `/mission/{mission_id}/sar/marine/vectors/current/` | GET | Mission | Current vectors |
| `/sar/marine/vectors/{tdv_id}/` | GET, DELETE | Mission | DELETE requires open |

## Searches

| Path | Methods | Scope | Owner requirements and variants |
|---|---|---|---|
| `/mission/{mission_id}/search/[notstarted,inprogress,completed]/` | GET | Mission | Search list |
| `/mission/{mission_id}/search/[notstarted,inprogress,completed]/kml/` | GET, HEAD | Mission | KML |
| `/search/{search_id}/` | GET | Mission or Asset | Both for mission members. An asset operator with an Asset token can request JSON for the search the asset is conducting while actively assigned to its mission. |
| `/search/{search_id}/` | DELETE | Mission | Deletion subject to search state |
| `/search/{search_id}/queue/` | POST, DELETE | Mission | Open. A selected asset must be actively assigned when queuing. |
| `/search/{search_id}/abandon/` | POST | Mission | Open, command rights for the searching asset |
| `/search/{search_id}/begin/` | POST | Asset | Operator, active assignment to the search’s open mission |
| `/search/{search_id}/finished/` | POST | Asset | Operator, active assignment to an open mission. The asset must be conducting the search. |
| `/search/find/closest/` | GET, POST | Asset | Operator with active assignment |
| `/search/[sector,expandingbox,trackline,shoreline]/create/` | GET, POST | Mission | Open datum mission, POST also requires read |
| `/search/creepingline/create/[track,polygon]/` | GET, POST | Mission | Open datum mission, POST also requires read |

## Cross-mission collections

Use `current` for open missions or `all` to include closed missions.
Latest positions and position histories require direct mission membership.
Other collections also include missions visible through organizations.

| Path | Methods | Scope |
|---|---|---|
| `/mission/[all,current]/assets/` | GET | Aggregate |
| `/mission/[all,current]/search/[notstarted,inprogress,completed]/` | GET | Aggregate |
| `/mission/[all,current]/data/[assets,users]/positions/latest/` | GET | Aggregate |
| `/mission/[all,current]/data/assets/{asset_id}/position/history/` | GET | Aggregate |
| `/mission/[all,current]/data/users/{user}/position/history/` | GET | Aggregate |
| `/mission/[all,current]/data/[pois,userlines,userpolygons]/current/` | GET | Aggregate |
| `/mission/[all,current]/image/list/[all,important]/` | GET | Aggregate |
| `/mission/[all,current]/sar/marine/vectors/current/` | GET | Aggregate |

## Current credential

| Path | Methods | Access |
|---|---|---|
| `/tokens/current/` | GET | Any scope with read **or** write permission. Header only. Returns scope, resource IDs, flags and expiry for this credential. No browser session access. |

The `expires` field is an ISO 8601 timestamp or `null` for no expiry.
HTTP 401 (`unauthorized`) does not distinguish between an expired,
revoked or invalid credential and an inactive owner.

## Session only

| Path | Methods | Access |
|---|---|---|
| `/tokens/settings/` | GET | Account settings and token management |
| `/tokens/` | GET, POST | Own credentials |
| `/tokens/revoke-all/` | GET, POST | Preview unrevoked count, then submit `confirm=yes` to revoke all your tokens |
| `/tokens/{token_id}/rotate/` | GET, POST | Preview expiry. Issue a replacement with `confirm=yes`, `expires` and an Idempotency-Key. Revoke the old token separately. |
| `/tokens/{token_id}/revoke/` | POST | Own credential |
| `/organization/` | POST | Create organization |
| `/` | GET | Mission selector |
| `/mission/new/` | GET | Mission creation form |
| `/mission/[all,current]/map/` | GET | Aggregate map |
| `/map/tile/layers/` | GET | Tile layers |
| `/icons/` | GET | Icon index |
| `/icons/{icon_id}.png` | GET | Icon file |

Django's `/accounts/` and `/admin/` subtrees reject API tokens for all
methods. Their normal login, password recovery and staff access rules apply.

## Verification

See the [endpoint matrix](../tokens/test_endpoint_matrix.py)
and integration cases for [header and session access](../tokens/test_integration.py),
[assignment status](../tokens/test_assignment_status.py),
[search permissions](../tokens/test_search_scope.py) and
[KML links](../tokens/test_kml_auth.py).
