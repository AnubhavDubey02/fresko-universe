# Fresko Universe runtime image: the official ERPNext v15 image plus the Fresko app.
# Built and boot-tested by .github/workflows/fresko-image.yml; a Mac only pulls it.
ARG ERPNEXT_IMAGE=frappe/erpnext:v15.121.2
FROM ${ERPNEXT_IMAGE}

USER frappe
WORKDIR /home/frappe/frappe-bench

COPY --chown=frappe:frappe fresko_universe /home/frappe/frappe-bench/apps/fresko_universe

# Fresko ships plain JS/CSS (no bundles): register the app and link its public assets.
RUN ./env/bin/pip install --no-cache-dir -e apps/fresko_universe \
 && touch sites/apps.txt \
 && (grep -qx fresko_universe sites/apps.txt || printf 'fresko_universe\n' >> sites/apps.txt) \
 && mkdir -p sites/assets \
 && ln -sfn /home/frappe/frappe-bench/apps/fresko_universe/fresko_universe/public sites/assets/fresko_universe \
 && rm -rf apps/fresko_universe/fresko_universe/tests apps/fresko_universe/tests

LABEL org.opencontainers.image.source="https://github.com/AnubhavDubey02/fresko-universe" \
      org.opencontainers.image.description="Fresko Universe on ERPNext v15"
