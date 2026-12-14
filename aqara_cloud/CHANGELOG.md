# Changelog

## 1.0.0

- 首次发布。
- Aqara 官方云 API 账号授权（短信/邮箱验证码）登录，Token 自动刷新与持久化。
- 全量设备发现与资源映射，不做设备型号白名单过滤。
- MQTT Discovery 接入 Home Assistant，覆盖 sensor/binary_sensor/switch/light/number/select/event 等实体。
- RocketMQ 实时推送 + 定时轮询兜底。
- Web UI 完成登录、状态查看、手动同步与退出。
- 支持用户自定义资源映射规则 `/data/resource_profiles.yaml`。
