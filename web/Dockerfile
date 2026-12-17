# base image
ARG NODE_VERSION=24.24.0
FROM node:${NODE_VERSION}-alpine AS base
LABEL maintainer="takatost@gmail.com"

# if you located in China, you can use aliyun mirror to speed up
# RUN sed -i 's/dl-cdn.alpinelinux.org/mirrors.aliyun.com/g' /etc/apk/repositories

# if you located in China, you can use taobao registry to speed up
# RUN npm config set registry https://registry.npmmirror.com

RUN apk add --no-cache tzdata
RUN corepack enable
ENV PNPM_HOME="/pnpm"
ENV PATH="$PNPM_HOME:$PATH"
ARG NEXT_PUBLIC_BASE_PATH=""
ENV NEXT_PUBLIC_BASE_PATH="$NEXT_PUBLIC_BASE_PATH"


# install packages
FROM base AS packages

WORKDIR /app

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml /app/
COPY patches /app/patches
COPY web/package.json /app/web/
COPY e2e/package.json /app/e2e/
COPY sdks/nodejs-client/package.json /app/sdks/nodejs-client/
COPY packages /app/packages

# Use packageManager from package.json
RUN corepack install

# Install workspace dependencies for the Docker build environment.
RUN pnpm install --frozen-lockfile --ignore-scripts

# build resources
FROM base AS builder
WORKDIR /app
COPY --from=packages /app/ .
COPY . .

WORKDIR /app/web
ENV NODE_OPTIONS="--max-old-space-size=4096"
ENV pnpm_config_verify_deps_before_run=false
# [staffos] The prefixes carry basePath, and are set below alongside it — a sub-path
# deployment serves the API under the same prefix as the page, so the two cannot be
# baked in independently.
# Next.js bakes basePath into the build output — routes-manifest, asset URLs and the Location
# of every framework redirect — so it cannot be read from the environment at runtime. The
# default below is a placeholder that entrypoint.sh replaces with NEXT_PUBLIC_BASE_PATH when
# the container starts (see web/docker/stamp-basepath.js), which keeps ONE image usable for a
# root deployment and for a sub-path one alike. Pass BUILD_BASE_PATH explicitly to bake a
# fixed prefix in instead and skip that startup step.
#
# The arg is named apart from NEXT_PUBLIC_BASE_PATH because the base stage sits upstream of
# pnpm install: giving that variable a value there changes the stage's cache key and forces
# the whole dependency layer to be rebuilt.
ARG BUILD_BASE_PATH="/__BASE_PATH__"
ENV NEXT_PUBLIC_BASE_PATH="$BUILD_BASE_PATH"
# Relative prefixes, so the browser targets the same origin that served the page and no host
# is hardcoded into the build; Nginx proxies them on to the api container. They have to carry
# basePath themselves: Next.js does not prepend it to fetch() URLs, only to its own assets and
# routes. Deriving them from BUILD_BASE_PATH here means the placeholder build gets the token
# too, so the same startup pass that stamps basePath also stamps these.
ENV NEXT_PUBLIC_API_PREFIX="$BUILD_BASE_PATH/console/api"
ENV NEXT_PUBLIC_PUBLIC_API_PREFIX="$BUILD_BASE_PATH/api"
RUN pnpm build


# production stage
FROM base AS production

ENV NODE_ENV=production
ENV DEPLOY_ENV=PRODUCTION
ENV CONSOLE_API_URL=http://127.0.0.1:5001
ENV APP_API_URL=http://127.0.0.1:5001
ENV MARKETPLACE_API_URL=https://marketplace.dify.ai
ENV MARKETPLACE_URL=https://marketplace.dify.ai
ENV PORT=3000
# Next.js standalone binds to HOSTNAME. Docker defaults it to the container ID, and
# net.Server.listen() takes an ID like 30889528e495 as a numeric backlog, not a host.
ENV HOSTNAME=0.0.0.0
ENV NEXT_TELEMETRY_DISABLED=1

# set timezone
ENV TZ=UTC
RUN ln -s /usr/share/zoneinfo/${TZ} /etc/localtime \
    && echo ${TZ} > /etc/timezone

# Create non-root user
ARG dify_uid=1001
RUN addgroup -S -g ${dify_uid} dify && \
    adduser -S -u ${dify_uid} -G dify -s /bin/ash -h /home/dify dify && \
    mkdir /app && \
    chown -R dify:dify /app


WORKDIR /app

COPY --from=builder --chown=dify:dify /app/web/public ./targets/next/web/public
COPY --from=builder --chown=dify:dify /app/web/.next/standalone ./targets/next/
COPY --from=builder --chown=dify:dify /app/web/.next/static ./targets/next/web/.next/static

# The image ships a placeholder basePath so one image serves both a root deployment and a
# sub-path one; entrypoint.sh stamps the real value in from NEXT_PUBLIC_BASE_PATH at start.
# The file list is precomputed here so startup does not scan the whole build output.
RUN grep -rl "__BASE_PATH__" targets > /app/basepath-files.txt 2>/dev/null || true; \
    chown dify:dify /app/basepath-files.txt

COPY --chown=dify:dify web/docker/stamp-basepath.js ./stamp-basepath.js
COPY --chown=dify:dify --chmod=755 web/docker/entrypoint.sh ./entrypoint.sh

ARG COMMIT_SHA
ENV COMMIT_SHA=${COMMIT_SHA}

USER dify
EXPOSE 3000
ENTRYPOINT ["/bin/sh", "./entrypoint.sh"]
