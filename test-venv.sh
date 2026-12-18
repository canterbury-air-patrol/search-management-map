#!/bin/bash

source venv/bin/activate

# The Django test client speaks plain HTTP, so disable HTTPS-only redirects
# (which default on when DEBUG is False) to stop every request 301'ing.
export SECURE_SSL=False

# Remove coverage data left by an earlier interrupted run, so it is not
# combined into this run's report.
coverage erase

# Run the tests in parallel; .coveragerc collects coverage from each worker
# process and the results are combined before the report.
coverage run ./manage.py test --parallel auto
RES=$?

# A failed merge or report must fail the script even when the tests passed.
coverage combine || exit 1

rm -fr htmlcov && coverage html || exit 1

exit $RES
