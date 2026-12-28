# Search Management Map

A system for planning and managing searches. Define a search area and monitor progress in real time.

## Getting Started

### Prerequisites

* python3 with venv and pip
* postgresql with postgis

### Fetching and start

```
git clone https://github.com/canterbury-air-patrol/search-management-map.git
cd search-management-map
./setup-venv.sh
# follow the instructions in the output from setup-venv.sh
./start-venv.sh
```

### With Docker
```
git clone https://github.com/canterbury-air-patrol/search-management-map.git
cd search-management-map
docker-compose up
```

#### You can run the tests under docker with:
```
docker-compose run app ./docker/app/test.sh
```

#### Configuration

The container generates `smm/local_settings.py` from the template at startup and
reads its configuration from environment variables (see `docker-compose.yaml`
for a working example):

| Variable | Purpose | Default |
| --- | --- | --- |
| `DB_HOST` | PostGIS host | (from template) |
| `DB_NAME` | Database name | (from template) |
| `DB_USER` | Database user | (from template) |
| `DB_PASS` | Database password | (from template) |
| `ALLOWED_HOSTS` | Comma-separated allowed hosts | `localhost` |
| `CSRF_TRUSTED_ORIGINS` | Comma-separated trusted origins | `http://localhost:8080` |
| `SECURE_SSL` | HTTPS-only cookies + SSL redirect. Defaults on (off when `DEBUG`); set `False` for plain-HTTP deployments | (off if `DEBUG`, else on) |
| `SECURE_HSTS_SECONDS` | Enable HSTS for this many seconds (e.g. `31536000`). Leave `0` until HTTPS-only is confirmed | `0` |
| `DJANGO_SUPERUSER_USERNAME` | Superuser created on first start, if set | (unset) |
| `DJANGO_SUPERUSER_PASSWORD` | Password for that superuser | (unset) |
| `DJANGO_SUPERUSER_EMAIL` | Email for that superuser | (unset) |

## API token activity

Sign in with a session and use `GET /tokens/` to see your tokens. The
`last_used` field is an ISO 8601 timestamp, or `null` if no use has been
recorded. It updates at most once per minute when the middleware authenticates
a request. A request counts even if the view later denies access to a specific
resource. Requests rejected by the middleware leave the timestamp unchanged.

## Retrying asset and asset type creation

Send an optional `Idempotency-Key` header with `POST /assets/`,
`POST /assets/types/` or `POST /assets/assettypes/`. Choose a nonblank key
of at most 255 characters for each creation and reuse it if the response
is lost. Keys belong to the authenticated caller. The two asset type URLs
share keys. Asset creation uses a separate set of keys.

The first request returns 201. A retry with the same validated fields
returns 200 with the existing record. For assets, these fields include the
name, type, owner and optional organization. Each attempt requires current
write access. Changing the payload returns 409. A retry after deletion,
ownership transfer or removal of the requested organization link returns
410. Without a key, each successful request creates a new record, even
when the name matches an existing one.

## API tokens

Open **API tokens** in the navigation bar to manage credentials. Use
**Revoke all** to review the affected count before disconnecting every
device and feed on your account. Your browser session stays signed in.

Run `python manage.py migrate` after upgrading. Sign in to manage your own
tokens. Use the session cookie and ordinary Django CSRF protection for POSTs.
Token management accepts form data and requires a session.

| Request | Result |
| --- | --- |
| `POST /tokens/` | Creates a token and returns its secret once in the `token` field |
| `GET /tokens/` | Lists metadata including ID, prefix, scope, expiry, last use and revocation |
| `POST /tokens/<id>/revoke/` | Revokes the token |

Include an optional `description` of up to 500 characters for operational
context. Keep passwords, secrets and personal details out of this field.
Descriptions are trimmed before retry comparisons and copied during rotation.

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
timestamp with an offset. If omitted, the server uses its configured default or maximum.

To create and view missions, issue an `all_missions` token with `can_read` and
`can_write` enabled and no organization restriction. Set `SMM_URL` to the
server URL and `SMM_TOKEN` to the secret.

```sh
curl -H "Authorization: Bearer $SMM_TOKEN" \
  --json '{"mission_name":"Coastal search"}' "$SMM_URL/mission/new/"
curl -H "Authorization: Bearer $SMM_TOKEN" "$SMM_URL/mission/list/"
```

Creation returns HTTP 201. Use the returned `mission.id` in
`GET /mission/{id}/details/` with the same authorization header and
`Accept: application/json` to retrieve details.

Set `TOKEN_DEFAULT_DAYS` and `TOKEN_MAX_DAYS` in the server environment
to whole days from 1 through 36500 using only ASCII digits (no signs,
spaces or separators). The default cannot exceed the maximum.
When you omit `expires`, the server uses `TOKEN_DEFAULT_DAYS` if set,
otherwise `TOKEN_MAX_DAYS`. With neither set, the token never expires.
An explicit expiry can exceed the default up to the maximum.
Changing these settings leaves existing credentials unchanged. Explicit
expiry on retries must still pass the current limit.

Store the returned secret securely. To rotate, select **Rotate**, confirm
the proposed expiry, update the client and test it before retiring the old token by prefix. A rotation
uses the same scope and permissions. The proposed lifetime is the shorter
of the original lifetime and the current default (or maximum).

### Retrying token creation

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

### Reporting an asset position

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
endpoint-specific and the owner's normal permissions still apply. See the
[endpoint and permission reference](docs/token-endpoints.md) before choosing a scope.

For mission asset status, a matching mission or asset token can read the
active assignment with read permission. Updates require write permission,
mission membership, operator rights and an open mission. With an `org` token,
both the mission and asset must be linked to that organization. With
`all_orgs`, the asset must be linked to at least one active organization.

### KML clients

Use a header when possible. Only the mission KML feeds for searches, points,
lines and polygons accept `?token=…`. These URL tokens must be read-only,
scoped to the specific mission and expire within seven days of creation.
This includes tokens issued without an explicit expiry when the server
assigns a lifetime of seven days or less. Setting a short default or
maximum can therefore make new read-only mission tokens usable in URLs.
URLs may be saved in history and logs. Redact the token parameter in access
logs and avoid sharing authenticated URLs.

## Deploying

The container runs under uWSGI. For other deployment options, refer to the
[Django WSGI deployment documentation](https://docs.djangoproject.com/en/stable/howto/deployment/wsgi/).

## Authors
See the list of [contributors](https://github.com/canterbury-air-patrol/search-management-map/contributors).

## License
This project is licensed under GNU GPLv2 see the [LICENSE.md](LICENSE.md) file for details.

## Acknowledgements
Thanks to all the wonderful people who wrote, tested, and provided feedback on the libraries and applications we used to make this.

## Token audit history

Staff with the Django `tokens.view_tokenevent` permission can inspect
read-only events in the admin site. Issuance, renaming, revocation and
administrative deletion record the time, actor, owner and token IDs.
This includes tokens deleted when staff remove a user or asset in the admin.
Events retain selected metadata including names and survive token cleanup.
Keep secrets out of names. Token values and digests are never copied into
the history. Existing credentials have no retroactive issuance event.

## Expiry reminders

Configure Django email delivery and `DEFAULT_FROM_EMAIL` in local settings.
For Django SMTP the command uses a 10-second socket timeout by default.
Set `EMAIL_TIMEOUT` to a positive finite number of seconds to override it.
The timeout applies per socket operation. Delivery holds locks on the owner,
token and any directly scoped organization, so slow mail can delay revocation.
Failed deliveries report the token ID and exception class on stderr.
Schedule `python manage.py remind_token_expiry --days 7` daily in the app
environment. This emails active owners with an email address when a live
token has at most seven days left. Messages identify it by name and prefix.
Each expiry and window gets one recorded reminder. A failed delivery can
be retried by rerunning the command. A crash between mail acceptance and
the database commit can result in a duplicate. No scheduler is installed.

## Token retention

Run `python manage.py list_retired_tokens` to inspect expired or revoked
records. Add `--owner 42` to filter by account ID. Preview cleanup with
`python manage.py cleanup_tokens --days 90`. Add `--apply` to delete
matching records for all owners. Choose a retention period of 1 to 36500 whole days.

The cutoff is exclusive and uses revocation time for revoked tokens and
expiry otherwise. Legacy revocations with no timestamp are retained.
Cleanup commits up to 500 deletions and their audit events per batch.
If interrupted, completed batches remain committed. Rerun the command
to process the remaining eligible tokens.

Cleanup keeps audit events and issuance reservations. Valid retries for
deleted tokens return HTTP 410.

## API errors

Token requests and token management endpoints return JSON errors with
`code`, a human-readable `message` and optional field details in `errors`.
The legacy `error` string mirrors `message` unless the endpoint already
provides a distinct identifier such as `invalid_timeline_order`.
Use HTTP status and `code`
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

Check `expires` while the credential is valid. Expired, revoked and
invalid credentials all return the same HTTP 401 response, as do
credentials belonging to inactive accounts.
