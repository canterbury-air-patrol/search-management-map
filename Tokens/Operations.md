---
sort: 2
title: Token administration
---
# Token administration

After upgrading, run `python manage.py migrate` and rebuild the frontend.
Users can then [manage their credentials](./) from **API tokens**.

## Lifetime limits

Set `TOKEN_DEFAULT_DAYS` and `TOKEN_MAX_DAYS` in the server environment
to whole days from 1 through 36500. The default cannot exceed the maximum.
With neither set, omitted expiry means no expiry. Changes apply to new
credentials only. Explicit expiry on retries must still pass the current
limit. KML URL credentials still have a seven-day limit.

If you only set a maximum, the server uses it as the default. A default
alone permits a longer explicit expiry. Invalid settings stop startup.

## Token audit history

Staff with the Django `tokens.view_tokenevent` permission can inspect
read-only events in the admin site. Issuance, renaming, revocation and
administrative deletion record the time, actor, owner and token IDs.
Events retain selected metadata including names and survive token cleanup.
Keep secrets out of names. Token values and digests are never copied into
the history. Existing credentials have no retroactive issuance event.

## Expiry reminders

Configure Django email delivery, a finite `EMAIL_TIMEOUT` (e.g. 10 seconds)
and `DEFAULT_FROM_EMAIL` in local settings. The token is locked during delivery.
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
Cleanup keeps audit events and issuance reservations. Valid retries for
deleted tokens return HTTP 410.
