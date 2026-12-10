# syntax=docker/dockerfile:1
# DustTrack frontend: Node build stage -> unprivileged Nginx runtime.

# ---- build: compile the React app into static files ----
FROM node:22.24.0-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html vite.config.js ./
COPY src ./src
# Browser-facing API base. "/api" = same origin (Nginx / Ingress routes it).
ARG VITE_API_BASE_URL=/api
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

# ---- runtime: static files served by non-root Nginx on port 8080 ----
FROM nginxinc/nginx-unprivileged:1.29.8-alpine AS runtime
# Where /api/* is proxied. Overridable at run time (Compose / Kubernetes).
ENV BACKEND_URL=http://backend:8000 \
    NGINX_ENVSUBST_FILTER=^BACKEND_URL$
COPY --chown=root:root nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --chown=root:root nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --chown=root:root --from=build /app/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
# The base image's entrypoint renders templates, then runs nginx in the
# foreground; nginx handles SIGQUIT for graceful shutdown.
STOPSIGNAL SIGQUIT
