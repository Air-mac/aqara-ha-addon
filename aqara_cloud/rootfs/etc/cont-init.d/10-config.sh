#!/usr/bin/with-contenv bashio

bashio::log.info "Preparing Aqara Cloud Bridge..."

# 确保数据目录存在（token.json / resource_profiles.yaml 都放在 /data 持久卷）
mkdir -p /data

if [ ! -f /data/resource_profiles.yaml ]; then
    cp /usr/lib/aqara-cloud/resource_profiles.yaml /data/resource_profiles.yaml 2>/dev/null || true
fi

TZ="$(bashio::config 'timezone' Asia/Shanghai)"
export TZ

bashio::log.info "Config ready. Timezone: ${TZ}"
