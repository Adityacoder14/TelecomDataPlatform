# =============================================================
# Telecom Management System - FRONTEND image (nginx)
# Serves the website and forwards /api/... to the backend container.
# =============================================================
FROM nginx:1.27-alpine

COPY frontend/ /usr/share/nginx/html/

# In Docker the API is reached through this same website at /api
COPY docker/config.docker.js /usr/share/nginx/html/config.js

COPY docker/nginx.conf /etc/nginx/conf.d/default.conf

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
