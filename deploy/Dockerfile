# Fresko Universe runtime image: the official ERPNext v15 image plus the Fresko app.
# Built and boot-tested by .github/workflows/fresko-image.yml; a Mac only pulls it.
ARG ERPNEXT_IMAGE=frappe/erpnext:v15.121.2
FROM ${ERPNEXT_IMAGE}

USER frappe
WORKDIR /home/frappe/frappe-bench

COPY --chown=frappe:frappe fresko_universe /home/frappe/frappe-bench/apps/fresko_universe

# The base image declares sites/ as a volume, so build-time edits there are discarded:
# apps.txt and the public-asset link are (re)created at startup by the compose configurator.
RUN ./env/bin/pip install --no-cache-dir -e apps/fresko_universe \
 && rm -rf apps/fresko_universe/fresko_universe/tests apps/fresko_universe/tests

LABEL org.opencontainers.image.source="https://github.com/AnubhavDubey02/fresko-universe" \
      org.opencontainers.image.description="Fresko Universe on ERPNext v15"
