---
sort: 4
title: API tokens
---
# API tokens

Use a separate token for each tracker, script or GIS feed. This lets you
disconnect one client without interrupting the rest.

## Connect a device

1. Sign in and open **API tokens** in the main navigation bar.
2. Enter a name and an optional description of up to 500 characters, such as the device location.
   Keep credentials and personal details out of both fields.
3. Choose the narrowest [scope and permissions](Endpoints.html) the device
   needs. Select a resource or enter its ID. For a tracker that only reports
   positions, choose **One asset**, enable **Write** and clear **Read**.
4. Choose a local expiry time, or leave it blank to use the server policy.
   If no default or maximum is configured, a blank expiry lasts until revocation.
5. Select **Create token** and copy the secret to the device’s secure storage.
   It appears only once. Use HTTPS for every request.

The table shows the prefix so you can identify the token without exposing
its secret. **Never used** means the server has no recorded authentication.
The last-used time updates at most once per minute. It can update even if
the server then denies access to a resource.

## Replace or disconnect a device

Choose **Rotate** and check the proposed expiry. The replacement keeps
the original scope and permissions. Its proposed lifetime is the shorter
of the original lifetime and the server default or maximum, when available.
Update the device, verify it works, then retire the old prefix. Until then,
the original remains usable unless it expires or is revoked.

If the connection drops, retry with the same fields in the same page.
If the server already issued a token, the retry identifies it without
showing the secret again. Revoke the lost credential and issue a replacement.

For a lost device, select **Revoke** and confirm its name and prefix. For
an account-wide incident, **Revoke all** previews the unrevoked count.
Confirming disconnects all clients and feeds using your tokens. You stay
signed in and can issue replacements.

## Integrate with the API

Browse the [endpoint reference](Endpoints.html).
Administrators can configure [lifetime limits, reminders and retention](Operations.html).

Token management requires your signed-in session and Django CSRF
protection. Send form data for POST requests.

| Request | Result |
| --- | --- |
| `POST /tokens/` | Creates a token and returns its secret once in the `token` field |
| `GET /tokens/` | Lists metadata including ID, prefix, scope, expiry, last use and revocation |
| `POST /tokens/<id>/revoke/` | Revokes the token |
| `GET /tokens/revoke-all/` | Previews the number of credentials that will be revoked |
| `POST /tokens/revoke-all/` | Revokes all your tokens with `confirm=yes` |
| `GET /tokens/<id>/rotate/` | Proposes an expiry for the replacement |
| `POST /tokens/<id>/rotate/` | Issues a replacement without revoking the original |

Supply a `name` and a `scope_type`. There is no default scope. Choose the
smallest applicable scope. Use `mission` with `mission_id`, `asset` with
`asset_id`, or `org` with `organization_id`. The collection scopes are `all_orgs`, `all_missions` and
`all_assets`. The last two accept an optional `organization_id` restriction.

Use `global` only when the client needs access across resource types.
Every scope remains subject to the owner's permissions.

Read access defaults to true. Write and admin default to false. Admin
requires write. Use an ISO 8601 timestamp with an offset for `expires`.
For rotation, GET the proposal, then POST `confirm=yes`, the proposed
`expires` (empty for no proposal) and a unique `Idempotency-Key` header.
If the request times out, repeat the POST with the same expiry and key.
A fresh proposal can change the expiry and cause HTTP 409 on retry.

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

## API errors

Token requests and token management endpoints return JSON errors with
`code`, a human-readable `message` and optional field details in `errors`.
The legacy `error` string mirrors `message`. Use HTTP status and `code`
for control flow. Common codes are `bad_request` (400), `unauthorized` (401),
`forbidden` (403), `not_found` (404), `method_not_allowed` (405),
`conflict` (409) and `gone` (410). Invalid credentials return a Bearer
challenge. Browser sessions still follow the normal login redirect.

## Inspecting a credential

Send `GET /tokens/current/` with a Bearer or X-API-Key header. Devices
can use read or write access, including write-only credentials. The
response lists only this token’s scope, resource IDs, permission flags
and expiry. These are upper bounds. The owner’s current roles, active
assignments and organization links still determine access.
