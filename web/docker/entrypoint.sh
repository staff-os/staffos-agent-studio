#!/bin/bash



# if you are using windows, you may need to convert the file to unix format
# you can use the Ubuntu terminal to convert this file to unix format
# otherwise, you may get the error after running the docker container

# sudo apt-get install dos2unix
# dos2unix entrypoint.sh


set -e

export NEXT_PUBLIC_DEPLOY_ENV=${DEPLOY_ENV}
export NEXT_PUBLIC_BASE_PATH=${NEXT_PUBLIC_BASE_PATH}

# [staffos] Next.js bakes basePath into the build output, so it cannot be read from the
# environment at runtime. The image ships a placeholder instead, and the value above is
# written into the build output here — see web/docker/stamp-basepath.js. That keeps one
# image usable for both a root deployment and a sub-path one, configured from .env alone.
#
# The marker makes a restart idempotent; recreating the container restores the pristine
# placeholder from the image layer, so changing NEXT_PUBLIC_BASE_PATH needs no rebuild.
# An image built with an explicit BUILD_BASE_PATH has no placeholder and no file list, so
# this is skipped entirely.
if [ -s /app/basepath-files.txt ] && [ ! -f /app/.basepath-applied ]; then
  node /app/stamp-basepath.js
  touch /app/.basepath-applied
fi
# [staffos] NEXT_PUBLIC_API_PREFIX and NEXT_PUBLIC_PUBLIC_API_PREFIX are deliberately not
# set here. The Dockerfile gives them a value before `next build`, and a NEXT_PUBLIC_
# variable that has a value at build time is inlined as a literal throughout the bundle —
# server code included — so assigning it at startup changes the environment and nothing
# else. It looked like CONSOLE_API_URL drove the browser's requests while the page in fact
# kept asking the built-in prefix. The prefixes carry basePath instead and are stamped in
# by the pass above, which is what makes them follow a sub-path deployment.
#
# CONSOLE_API_URL still matters to the api container, which builds absolute links from it.
export NEXT_PUBLIC_APP_WEB_URL=${NEXT_PUBLIC_APP_WEB_URL:-${APP_WEB_URL}}
export NEXT_PUBLIC_WEB_PREFIX=${NEXT_PUBLIC_WEB_PREFIX:-${CONSOLE_WEB_URL}}
export NEXT_PUBLIC_MARKETPLACE_API_PREFIX=${MARKETPLACE_API_URL}/api/v1
export NEXT_PUBLIC_MARKETPLACE_URL_PREFIX=${MARKETPLACE_URL}
export NEXT_PUBLIC_SOCKET_URL=${NEXT_PUBLIC_SOCKET_URL}
export NEXT_PUBLIC_COOKIE_DOMAIN=${NEXT_PUBLIC_COOKIE_DOMAIN}

# [staffos] enterprise console
#
# ENTERPRISE_MODE is the switch: on, every customisation below takes its enterprise value
# without being named. The per-item variables below are overrides, for the deployment that
# wants one of them the other way.
export NEXT_PUBLIC_ENTERPRISE_MODE=${ENTERPRISE_MODE:-false}

export NEXT_PUBLIC_BRAND_NAME=${BRAND_NAME:-Dify}
export NEXT_PUBLIC_BRAND_NAME_ZH_HANS=${BRAND_NAME_ZH_HANS}
export NEXT_PUBLIC_DOC_BASE_URL=${DOC_BASE_URL}

# Passed through only when actually set: an unset override has to reach the app as unset, or
# ENTERPRISE_MODE can no longer imply anything for it.
staffos_override() {
  eval "staffos_value=\${$1:-}"
  if [ -n "${staffos_value}" ]; then
    export "NEXT_PUBLIC_$1=${staffos_value}"
  fi
  unset staffos_value
}

staffos_override ENTERPRISE_SKIN
staffos_override ENTERPRISE_COPY
staffos_override ENTERPRISE_ENTITY_ICONS
staffos_override ENTERPRISE_EMBEDDED_CONSOLE
staffos_override ENTERPRISE_EMBEDDED_KEEP_NAV
staffos_override STAFFOS_PORTAL_BRIDGE
staffos_override ENTERPRISE_BRAND_ASSETS
staffos_override SPLIT_INTEGRATIONS_NAV
staffos_override ENTERPRISE_HOME
staffos_override SHOW_WORKSPACE_SWITCHER
staffos_override SHOW_DOC_LINKS
staffos_override SHOW_COMMUNITY_LINKS
staffos_override SHOW_PLUGIN_DEBUG_ENTRY
staffos_override SHOW_GITHUB_INSTALL_SOURCE
staffos_override SHOW_LEGAL_NOTICES
staffos_override SHOW_EXTERNAL_DATA_SOURCES

export NEXT_PUBLIC_SENTRY_DSN=${SENTRY_DSN}
export NEXT_PUBLIC_SITE_ABOUT=${SITE_ABOUT}
export NEXT_TELEMETRY_DISABLED=${NEXT_TELEMETRY_DISABLED}

export NEXT_PUBLIC_AMPLITUDE_API_KEY=${AMPLITUDE_API_KEY}
export NEXT_PUBLIC_TURNSTILE_SITE_KEY=${TURNSTILE_SITE_KEY}
export NEXT_PUBLIC_COOKIEYES_SITE_KEY=${NEXT_PUBLIC_COOKIEYES_SITE_KEY:-${COOKIEYES_SITE_KEY}}
export NEXT_PUBLIC_WEBAPP_COOKIEYES_SITE_KEY=${NEXT_PUBLIC_WEBAPP_COOKIEYES_SITE_KEY:-${WEBAPP_COOKIEYES_SITE_KEY}}

export NEXT_PUBLIC_TEXT_GENERATION_TIMEOUT_MS=${TEXT_GENERATION_TIMEOUT_MS}
export NEXT_PUBLIC_WORKFLOW_GENERATION_TIMEOUT_MS=${NEXT_PUBLIC_WORKFLOW_GENERATION_TIMEOUT_MS:-${WORKFLOW_GENERATION_TIMEOUT_MS:-180000}}
export NEXT_PUBLIC_CSP_WHITELIST=${CSP_WHITELIST}
export NEXT_PUBLIC_ALLOW_EMBED=${ALLOW_EMBED}
export NEXT_PUBLIC_ALLOW_INLINE_STYLES=${ALLOW_INLINE_STYLES:-false}
export NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_EXTRA_CHARS="${NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_EXTRA_CHARS:-${MARKDOWN_FORM_FIELD_NAME_EXTRA_CHARS:-}}"
export NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_MAX_LENGTH="${NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_MAX_LENGTH:-${MARKDOWN_FORM_FIELD_NAME_MAX_LENGTH:-}}"
export NEXT_PUBLIC_ALLOW_UNSAFE_DATA_SCHEME=${ALLOW_UNSAFE_DATA_SCHEME:-false}
export NEXT_PUBLIC_TOP_K_MAX_VALUE=${TOP_K_MAX_VALUE}
export NEXT_PUBLIC_INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH=${INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH}
export NEXT_PUBLIC_MAX_TOOLS_NUM=${MAX_TOOLS_NUM}
export NEXT_PUBLIC_ENABLE_WEBSITE_JINAREADER=${ENABLE_WEBSITE_JINAREADER:-true}
export NEXT_PUBLIC_ENABLE_WEBSITE_FIRECRAWL=${ENABLE_WEBSITE_FIRECRAWL:-true}
export NEXT_PUBLIC_ENABLE_WEBSITE_WATERCRAWL=${ENABLE_WEBSITE_WATERCRAWL:-true}
export NEXT_PUBLIC_ENABLE_SINGLE_DOLLAR_LATEX=${NEXT_PUBLIC_ENABLE_SINGLE_DOLLAR_LATEX:-false}
export NEXT_PUBLIC_ENABLE_FEATURE_PREVIEW=${NEXT_PUBLIC_ENABLE_FEATURE_PREVIEW:-true}
export NEXT_PUBLIC_ENABLE_HITL_IM=${NEXT_PUBLIC_ENABLE_HITL_IM:-true}
export NEXT_PUBLIC_ENABLE_ACCESS_TOKEN=${NEXT_PUBLIC_ENABLE_ACCESS_TOKEN:-false}
export NEXT_PUBLIC_ENABLE_AGENT_V2=${NEXT_PUBLIC_ENABLE_AGENT_V2:-${ENABLE_AGENT_V2:-false}}
export NEXT_PUBLIC_LOOP_NODE_MAX_COUNT=${LOOP_NODE_MAX_COUNT}
export NEXT_PUBLIC_MAX_PARALLEL_LIMIT=${MAX_PARALLEL_LIMIT}
export NEXT_PUBLIC_MAX_ITERATIONS_NUM=${MAX_ITERATIONS_NUM}
export NEXT_PUBLIC_MAX_TREE_DEPTH=${MAX_TREE_DEPTH}

exec node /app/targets/next/web/server.js
