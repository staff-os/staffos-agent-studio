#!/bin/bash

HTTPS_CONFIG=''

if [ "${NGINX_HTTPS_ENABLED}" = "true" ]; then
    # Check if the certificate and key files for the specified domain exist
    if [ -n "${CERTBOT_DOMAIN}" ] && \
       [ -f "/etc/letsencrypt/live/${CERTBOT_DOMAIN}/${NGINX_SSL_CERT_FILENAME}" ] && \
       [ -f "/etc/letsencrypt/live/${CERTBOT_DOMAIN}/${NGINX_SSL_CERT_KEY_FILENAME}" ]; then
        SSL_CERTIFICATE_PATH="/etc/letsencrypt/live/${CERTBOT_DOMAIN}/${NGINX_SSL_CERT_FILENAME}"
        SSL_CERTIFICATE_KEY_PATH="/etc/letsencrypt/live/${CERTBOT_DOMAIN}/${NGINX_SSL_CERT_KEY_FILENAME}"
    else
        SSL_CERTIFICATE_PATH="/etc/ssl/${NGINX_SSL_CERT_FILENAME}"
        SSL_CERTIFICATE_KEY_PATH="/etc/ssl/${NGINX_SSL_CERT_KEY_FILENAME}"
    fi
    export SSL_CERTIFICATE_PATH
    export SSL_CERTIFICATE_KEY_PATH

    # set the HTTPS_CONFIG environment variable to the content of the https.conf.template
    HTTPS_CONFIG=$(envsubst < /etc/nginx/https.conf.template)
    export HTTPS_CONFIG
    # Substitute the HTTPS_CONFIG in the default.conf.template with content from https.conf.template
    envsubst '${HTTPS_CONFIG}' < /etc/nginx/conf.d/default.conf.template > /etc/nginx/conf.d/default.conf
fi
export HTTPS_CONFIG

if [ "${NGINX_ENABLE_CERTBOT_CHALLENGE}" = "true" ]; then
    ACME_CHALLENGE_LOCATION='location /.well-known/acme-challenge/ { root /var/www/html; }'
else
    ACME_CHALLENGE_LOCATION=''
fi
export ACME_CHALLENGE_LOCATION

env_vars=$(printenv | cut -d= -f1 | sed 's/^/$/g' | paste -sd, -)

envsubst "$env_vars" < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf
envsubst "$env_vars" < /etc/nginx/proxy.conf.template > /etc/nginx/proxy.conf

envsubst "$env_vars" < /etc/nginx/conf.d/default.conf.template > /etc/nginx/conf.d/default.conf

# [staffos] Sub-path deployment. NGINX_BASE_PATH is the prefix an outer proxy serves this
# stack under (/dify, say); empty means a plain root install and leaves the config untouched.
#
# This runs after env_vars is built on purpose. The list comes from printenv piped through
# cut, which reads a multi-line value as several variable names, and one of the lines here
# would enter it as $socket_io_upstream — an Nginx variable the pass above would then blank.
# Naming the one variable to substitute also keeps every other Nginx $variable intact.
BASE_PATH_CONFIG=''
BASE_PATH_WEB_REWRITE=''
if [ -n "${NGINX_BASE_PATH}" ]; then
    BASE_PATH_CONFIG=$(envsubst '${NGINX_BASE_PATH},${NGINX_SOCKET_IO_UPSTREAM}' < /etc/nginx/basepath.conf.template)
    # [staffos] Gateways such as StaffOS platform-gateway strip /apps/<productKey> (StripPrefix=2)
    # before proxying to this Nginx, while Next.js expects requests to carry NEXT_PUBLIC_BASE_PATH.
    if [ "${NGINX_REWRITE_STRIPPED_BASE_PATH}" = "true" ]; then
        BASE_PATH_WEB_REWRITE="rewrite ^/(.*)\$ ${NGINX_BASE_PATH}/\$1 break;"
    fi
fi
export BASE_PATH_CONFIG
export BASE_PATH_WEB_REWRITE
envsubst '${BASE_PATH_CONFIG},${BASE_PATH_WEB_REWRITE}' < /etc/nginx/conf.d/default.conf > /etc/nginx/conf.d/default.conf.tmp
mv /etc/nginx/conf.d/default.conf.tmp /etc/nginx/conf.d/default.conf

# Start Nginx using the default entrypoint
exec nginx -g 'daemon off;'
