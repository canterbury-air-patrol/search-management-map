---
sort: 4
title: API tokens
---
# API tokens

Use a separate token for each device or integration so you can revoke one
credential without interrupting the others. Check the
[endpoint and permission reference](Endpoints.html) before choosing a scope.

## Issue and manage tokens

Sign in to manage your own tokens. Send form data using your session
cookie and Django’s CSRF protection. A token cannot manage other tokens.

| Request | Result |
| --- | --- |
| `POST /tokens/` | Creates a token and returns its secret once in the `token` field |
| `GET /tokens/` | Lists metadata including ID, prefix, scope, expiry, last use and revocation |
| `POST /tokens/<id>/revoke/` | Revokes the token |

Supply a `name` and a `scope_type`. There is no default scope. Choose the
smallest applicable scope. Use `mission` with `mission_id`, `asset` with
`asset_id`, or `org` with `organization_id`. The collection scopes are `all_orgs`, `all_missions` and
`all_assets`. The last two accept an optional `organization_id` restriction.

Use `global` only when the client needs access across resource types.
Every scope remains subject to the owner's permissions.

A null `last_used` means the token has never authenticated. The server
refreshes this timestamp at most once per minute, before the view checks
resource access. A timestamp alone cannot confirm that an operation succeeded.

Tokens default to read access only. Set `can_read`, `can_write` and `can_admin`
explicitly as needed. Admin requires write. Set `expires` to a future ISO 8601
timestamp with an offset. Omitting it creates a token without an expiry.
Store the returned secret securely. To rotate it, issue a replacement, update
the client, then revoke the old token.

### Example request

To issue a write-only credential for asset 42, use the session and CSRF
cookies from the same signed-in client. Visiting the mission selector at
`/` sets the CSRF cookie. Replace the placeholders with the values for
your server and use a new issuance key for each device.

```http
POST /tokens/ HTTP/1.1
Host: smm.example.org
Origin: https://smm.example.org
Cookie: sessionid=<session>; csrftoken=<csrf>
X-CSRFToken: <csrf>
Idempotency-Key: <unique-key>
Content-Type: application/x-www-form-urlencoded

name=tracker&scope_type=asset&asset_id=42&can_write=true&can_read=false
```

Keep the session cookies private. Give the device only the returned
`token` value.

## Retrying token creation

Send an optional `Idempotency-Key` header with `POST /tokens/`. Use a unique
value such as a UUID (1–255 characters, excluding blank values) per intended
credential. Without a key, each successful POST creates a separate token.

The first successful request returns HTTP 201 and the secret once. After a
timeout, retry as the same signed-in user with the same key and form fields.
Requests must still pass validation. A repeat returns HTTP 200 with current
metadata, including revocation status, and **no secret**. If you lost the
secret, revoke that token by ID and create a replacement with a fresh key.

Changing validated inputs under a used key returns HTTP 409. Keys remain
reserved for the account even after revocation or deletion. If the original
token was deleted, a matching valid retry returns HTTP 410.

## Reporting an asset position

For asset 42, create a token with `name=tracker`, `scope_type=asset`,
`asset_id=42`, `can_write=true` and `can_read=false`. With the secret in
`SMM_TOKEN`, send a form POST over HTTPS using the device's coordinates.

```sh
curl --fail --header "Authorization: Bearer $SMM_TOKEN" \
  --data 'lat=-43.5&lon=172.5&heading=90' \
  https://smm.example.org/data/assets/42/position/add/
```

The owner must have recording rights. Positions are saved only while the
asset has an active mission assignment. Without one the server returns
`Continue`. Clients can also use the `X-API-Key` header. Token support is
endpoint-specific and the owner's normal permissions still apply.

For mission asset status, a matching mission or asset token can read the
active assignment with read permission. Updates require write permission,
mission membership, operator rights and an open mission. With an `org` token,
both the mission and asset must be linked to that organization. With
`all_orgs`, the asset must be linked to at least one active organization.

## KML clients

Use a header when possible. Only the mission KML feeds for searches, points,
lines and polygons accept `?token=…`. These URL tokens must be read-only,
scoped to the specific mission and expire within seven days of creation.
URLs may be saved in history and logs. Redact the token parameter in access
logs and avoid sharing authenticated URLs.
