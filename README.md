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

## Deploying

The container runs under uWSGI. For other deployment options, refer to the
[Django WSGI deployment documentation](https://docs.djangoproject.com/en/stable/howto/deployment/wsgi/).

## Authors
See the list of [contributors](https://github.com/canterbury-air-patrol/search-management-map/contributors).

## License
This project is licensed under GNU GPLv2 see the [LICENSE.md](LICENSE.md) file for details.

## Acknowledgements
Thanks to all the wonderful people who wrote, tested, and provided feedback on the libraries and applications we used to make this.
