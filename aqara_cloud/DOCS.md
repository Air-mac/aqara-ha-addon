# Aqara Cloud Bridge

通过 **Aqara 官方云 API** 把 Aqara 账号下的设备接入 Home Assistant。使用你自己的开发者应用身份 + Aqara 账号短信验证码授权，无需 HomeKit 配对。

## 前置准备（一次性）

1. 注册并实名认证 [Aqara IoT 开发者平台](https://developer.aqara.com/)（个人认证免费）。
2. 创建应用，拿到 **AppId / AppKey / KeyId**（国内用户请展开「中国服务」对应的密钥）。
3. 在应用详情 → 消息推送 → 选择 **中国服务 + MQ 消息推送 + 全订阅** 并保存（这样才有实时状态推送）。
4. 确认 Home Assistant 已安装 **Mosquitto broker** 插件，并且 MQTT 集成已配置。

> 免费额度通常为 10 万次 API 调用/月，设备多时可按需在开发者后台升级。

## 安装（添加到 Home Assistant）

> 仅支持 HA OS / Supervised；Core / Container 原生安装不支持 Add-on。

1. HA 侧边栏 → **设置** → **加载项** → 右下角 **加载项仓库**。
2. 右上角 **⋮** → **仓库** → 粘贴 `https://github.com/Air-mac/aqara-ha-addon` → **添加**。
3. 关闭并点 **↻ 刷新**，在商店里搜到 **Aqara Cloud Bridge** → **安装**。
4. 配置页填写 `app_id`/`app_key`/`key_id`、`region: CN`、MQTT（`core-mosquitto`:1883，账号密码按实际，未设留空），其余默认 → **保存**。
5. **启动**，刷新页面后从侧边栏打开插件 **Web UI**，用 Aqara 账号 + 短信验证码登录，设备自动同步。
6. 在 **设置 → 设备与服务 → 实体** 查看同步过来的设备。

完整图文步骤见仓库首页 README。

## 登录（Aqara 账号）

在 Web UI 中：
1. 输入你的 Aqara 手机号或邮箱（与 Aqara Home App 一致）。
2. 点击 **发送验证码**，Aqara 官方会发短信/邮件。
3. 输入验证码，点击 **登录并同步设备**。

Token 保存在 `/data/token.json`（权限 600）。验证码申请时 `accessTokenValidity` 使用官方允许的 `30d`，accessToken 到期后会自动用 refreshToken 刷新；也可随时在 Web UI 重新登录。

## 设备功能

- 自动拉取账号下**全部设备**（含网关下的子设备）和每个型号**全部开放的 resource**。
- 按资源语义自动映射为 HA 实体：开关、灯、窗帘、温湿度、功率/电量、人体/门窗/水浸/烟雾、事件按钮、空调温控等。
- 未识别的资源也不会丢弃：可读资源生成 sensor，可写资源生成 number/text，事件生成 event 实体。
- 实时状态来自 RocketMQ 推送；`poll_interval` 秒轮询作为兜底。
- 控制命令通过 MQTT 回调写入 Aqara 云 API。

## 自定义映射（高级）

如果某个资源的单位/变换不对，编辑 `/data/resource_profiles.yaml`：

```yaml
rules:
  - match: id_prefix      # name_kw | id_prefix | id_regex
    value: "0.1.85"
    platform: sensor
    device_class: temperature
    unit: "°C"
    transform: x0.01
```

保存后在 Web UI 点击「立即重新同步设备」。内置规则见容器 `/usr/lib/aqara-cloud/mapping.py`。

## 常见问题

- **MQTT 连不上**：确认 Mosquitto 插件已启动，配置页 mqtt_host 为 `core-mosquitto`，端口 1883，用户名/密码与 Mosquitto broker 的 Logins 一致。
- **发送验证码报 302**：确认凭据已填写并重启插件；`accessTokenValidity` 必须是官方支持的 `1~24h` 或 `1~30d`，插件已使用 `30d`。
- **发送验证码报 106 / 签名无效**：先查收 Aqara 开发者账号邮箱。若收到“API 调用/消息推送超过每月 10 万次免费额度、已停止项目数据服务”的通知，需联系 Aqara 商务恢复服务或升级配额；否则确认 AppId/AppKey/KeyId 来自同一个**已审核通过**的应用。非付费个人账号通常只能使用开发者后台的默认项目，新建项目在审核中也可能返回 106。也可以尝试把 KeyId 开头的 `K.` 去掉后重启插件。
- **实时状态不更新**：开发者后台未开启 MQ 消息推送/全订阅，或镜像缺少 `librocketmq.so`；此时轮询仍可更新状态。
- **API 返回 108/109**：token 过期，插件会自动刷新；若持续失败请在 Web UI 重新登录。
- **API 配额不够 / 项目数据服务被停**：先停用重复的 Aqara 桥接插件，只保留一个 MQ 推送消费者；把 `poll_interval` 调到 `300` 秒；不要多个集成同时对同一账号高频轮询。个人账号免费额度通常为 10 万次/月，超出后需联系 Aqara 恢复或升级配额。
- **实体太多**：可在配置里用 `exclude_resource_patterns` 隐藏诊断类资源（如 `8.0.*`）。
