ARG BUILD_FROM=ghcr.io/hassio-addons/base-python:13.1.3
FROM $BUILD_FROM

ENV LANG C.UTF-8

# 安装运行依赖：ca 证书、时区数据、MQTT 客户端、rocketmq C 库
RUN apk add --no-cache \
        ca-certificates \
        tzdata \
        libstdc++ \
        libgcc \
        curl \
        jq \
    && python3 -m pip install --no-cache-dir \
        aiohttp==3.11.11 \
        paho-mqtt==1.6.1 \
        pyyaml==6.0.2

# 复制助手脚本、s6 服务定义和 Python 程序
COPY rootfs /

# 复制 rocketmq 动态库（提交者需把 3rd_libs/<arch>/librocketmq.so 放到构建上下文）
COPY 3rd_libs /tmp/3rd_libs
RUN arch="$(uname -m)"; \
    case "$arch" in \
      x86_64)  lib=/tmp/3rd_libs/x86_64/librocketmq.so ;; \
      aarch64) lib=/tmp/3rd_libs/aarch64/librocketmq.so ;; \
      armv7l)  lib=/tmp/3rd_libs/armv7l/librocketmq.so ;; \
      *)       lib=/tmp/3rd_libs/x86_64/librocketmq.so ;; \
    esac; \
    if [ -f "$lib" ]; then cp "$lib" /usr/local/lib/librocketmq.so; ldconfig /usr/local/lib 2>/dev/null || true; fi; \
    python3 -m pip install --no-cache-dir rocketmq==0.4.4 || true; \
    rm -rf /tmp/3rd_libs

# 赋予执行权限（服务脚本直接 exec python3 main.py，无需 /usr/bin/aqara-bridge）
RUN chmod +x /etc/cont-init.d/*.sh \
    && chmod +x /etc/services.d/aqara-bridge/run \
    && chmod +x /etc/services.d/aqara-bridge/finish

EXPOSE 8099

LABEL io.hass.version="1.0.0" \
      io.hass.type="addon" \
      io.hass.arch="amd64,aarch64,armv7"
