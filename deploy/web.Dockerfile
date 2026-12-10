# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1 INTERNAL_API_ORIGIN=http://api:8200
WORKDIR /work
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN mkdir -p public && npm run build

FROM node:24-bookworm-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
WORKDIR /app
COPY --from=build --chown=node:node /work/.next/standalone ./
COPY --from=build --chown=node:node /work/.next/static ./.next/static
COPY --from=build --chown=node:node /work/public ./public
USER node
CMD ["node", "server.js"]
