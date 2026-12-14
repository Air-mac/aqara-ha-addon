# Aqara Cloud Bridge（Home Assistant Add-on）

用 **Aqara 账户直接登录**（官方短信/邮箱验证码授权），把 Aqara 设备**全量属性与事件**接入 Home Assistant 的 Supervisor 插件。

## 目录结构

```
aqara-ha-addon/
├── repository.yaml                  # 添加到 HA 的插件仓库
├── README.md
└── aqara_cloud/                     # 插件本体
    ├── config.yaml                  # 配置 schema（Web UI / MQTT / 资源过滤）
    ├── build.yaml                   # 多架构构建
    ├── Dockerfile
    ├── DOCS.md                      # HA 插件详情页文档
    ├── CHANGELOG.md
    ├── translations/{zh,en}.yaml
    └── rootfs/
        ├── etc/cont-init.d/10-config.sh
        ├── etc/services.d/aqara-bridge/{run,finish}
        └── usr/lib/aqara-cloud/
            ├── main.py              # 主程序
            ├── aqara_api.py         # 官方云 API + 签名 + Token
            ├── auth_server.py       # 登录 Web UI
            ├── discovery.py         # 设备/资源发现
            ├── mapping.py           # 资源 -> 实体语义映射
            ├── models.py
            ├── mqtt_bridge.py       # MQTT Discovery + 命令
            ├── push_listener.py     # RocketMQ 推送
            └── resource_profiles.yaml  # 用户可编辑映射规则
```

## 快速开始

1. 申请 Aqara IoT 开发者账号并完成个人认证，创建应用拿到 `AppId`、`AppKey`、`KeyId`（国内选「中国服务」密钥）。
2. 在应用的「消息推送」中开启 **中国服务 + MQ 消息推送 + 全订阅**。
3. 把本仓库地址加入 HA 的加载项仓库，安装并启动 **Aqara Cloud Bridge**。
4. 配置页填写 AppId / AppKey / KeyId、区域（CN）、MQTT 信息。
5. 打开插件 Web UI，用 Aqara 手机号/邮箱 + 短信验证码登录，设备会自动同步到 HA。

## 为什么"不阉割"

- 不按设备型号做白名单：直接读取每个设备开放的**全部 resource**，逐个生成实体。
- 未识别的资源按类型兜底（sensor / number / text / event），不会静默丢弃。
- 控制走官方 `write.resource.device`，状态走官方 `query.resource.value` + RocketMQ 推送。
- 映射规则可用 `/data/resource_profiles.yaml` 覆盖，适配任何新设备。

## 注意事项

- 需要 Aqara 开发者账号（免费实名认证），这是官方云 API 的硬性要求。
- 实时推送依赖镜像中的 `librocketmq.so`；若缺失，会自动降级为轮询（状态仍可用，实时性略差）。
- 使用前请确认 MQTT broker（Mosquitto 插件）已运行。
- 详细配置和排错见 `aqara_cloud/DOCS.md`。
