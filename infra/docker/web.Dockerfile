# syntax=docker/dockerfile:1.7
# Project Voice dashboard image. Build context: repository root.

FROM node:22-alpine AS base
RUN npm install -g pnpm@12.8.1
WORKDIR /repo

FROM base AS deps
COPY pnpm-lock.yaml pnpm-workspace.yaml package.json ./
COPY apps/web/package.json apps/web/package.json
RUN pnpm install --frozen-lockfile --filter @pv/web...

FROM deps AS build
COPY apps/web apps/web
ENV NEXT_TELEMETRY_DISABLED=1
RUN pnpm --filter @pv/web build

FROM node:22-alpine AS runtime
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
RUN addgroup -S -g 10001 pv && adduser -S -u 10001 -G pv pv
WORKDIR /app
COPY --from=build --chown=pv:pv /repo/apps/web/.next/standalone ./
COPY --from=build --chown=pv:pv /repo/apps/web/.next/static ./apps/web/.next/static
# Standalone output omits public/ (audio worklets, icons).
COPY --from=build --chown=pv:pv /repo/apps/web/public ./apps/web/public
USER pv
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/login').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
CMD ["node", "apps/web/server.js"]
