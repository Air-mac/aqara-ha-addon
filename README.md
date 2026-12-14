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

## 如何添加到 Home Assistant

> 只支持 **HA OS / Supervised**（Add-on 需要在 Supervisor 下运行）。Core / Container 原生安装无法直接用 Add-on。

### 第 0 步：准备（一次性）

1. 申请 [Aqara IoT 开发者平台](https://developer.aqara.com/) 账号并完成个人实名认证（免费）。
2. 创建应用，拿到 **AppId / AppKey / KeyId**（国内用户展开「中国服务」对应的密钥）。
3. 在应用详情 → 消息推送里开启 **中国服务 + MQ 消息推送 + 全订阅** 并保存（否则没有实时推送，只有轮询）。
4. 确认 HA 已安装 **Mosquitto broker** 加载项，且在「设置 → 设备与服务」里已配置 MQTT 集成。

### 第 1 步：添加加载项仓库

1. HA 侧边栏 → **设置** → **加载项**。
2. 右下角点 **加载项仓库**（Add-on store）。
3. 右上角点 **⋮**（三个点）→ **仓库**（Repositories）。
4. 在「添加仓库」框里粘贴：
   ```
   https://github.com/Air-mac/aqara-ha-addon
   ```
   然后点 **添加**。
5. 关闭对话框，点右上角 **↻ 刷新**，商店里就能搜到 **Aqara Cloud Bridge**。

### 第 2 步：安装插件

在加载项商店点进 **Aqara Cloud Bridge** → **安装**。等编译/拉取镜像完成（首次可能几分钟）。

### 第 3 步：配置

在插件的「配置」页填写：

| 配置项 | 填什么 |
| --- | --- |
| `app_id` / `app_key` / `key_id` | 第 0 步拿到的开发者应用凭据 |
| `region` | 国内选 `CN` |
| `mqtt_host` / `mqtt_port` | 默认 `core-mosquitto` / `1883`，一般不用改 |
| `mqtt_user` / `mqtt_password` | Mosquitto 的用户名密码；若未设留空 |
| `account` / `account_type` | 可留空，登录时在 Web UI 里输；`account_type`：`0`=手机号，`1`=邮箱 |
| `poll_interval` | 轮询秒数，默认 60（有推送时仅兜底） |

其余保持默认即可，点 **保存**。

### 第 4 步：启动并登录

1. 点 **启动**，等日志出现 Web UI 就绪。
2. 刷新 HA 页面，侧边栏会出现 **Aqara Cloud Bridge** 的 Web UI 入口，点开。
3. 输入 Aqara **手机号或邮箱** → 点「发送验证码」→ 填验证码 → 「登录并同步设备」。
4. 设备会自动同步到 HA：**设置 → 设备与服务 → 实体** 里查看。

> Token 保存在 `/data/token.json`（权限 600），默认 10 年有效、过期自动刷新；也可在 Web UI 重新登录。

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
