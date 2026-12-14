"""Aqara Cloud Bridge 主程序：授权 + 发现 + MQTT 桥接 + 实时推送/轮询。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import time
from typing import Any, Dict, List

import aiohttp

from aqara_api import AqaraCloud
from auth_server import AuthServer
from discovery import build_all_entities, discover_devices
from models import Device
from mqtt_bridge import MqttBridge
from push_listener import PushListener

LOGGER = logging.getLogger("aqara")
DATA_DIR = "/data"
OPTIONS_FILE = os.path.join(DATA_DIR, "options.json")
TOKEN_FILE = os.path.join(DATA_DIR, "token.json")


def load_options() -> Dict[str, Any]:
    try:
        with open(OPTIONS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        LOGGER.warning("Cannot read %s (%s); using defaults/env", OPTIONS_FILE, exc)
        return {}


def opt(options: Dict[str, Any], key: str, default: Any, env: str = "") -> Any:
    value = options.get(key, default)
    if env and os.environ.get(env):
        value = os.environ[env]
    return value


class Bridge:
    def __init__(self) -> None:
        self.options = load_options()
        self.loop = asyncio.get_running_loop()
        self.session = aiohttp.ClientSession()
        self.cloud = AqaraCloud(
            session=self.session,
            app_id=str(opt(self.options, "app_id", "", "APP_ID")),
            app_key=str(opt(self.options, "app_key", "", "APP_KEY")),
            key_id=str(opt(self.options, "key_id", "", "KEY_ID")),
            region=str(opt(self.options, "region", "CN", "REGION")),
            token_file=TOKEN_FILE,
        )
        self.mqtt: MqttBridge = None  # type: ignore[assignment]
        self.web: AuthServer = None  # type: ignore[assignment]
        self.push: PushListener = None  # type: ignore[assignment]
        self.tasks: List[asyncio.Task] = []
        self._sync_lock = asyncio.Lock()
        self._stats = {"devices": 0, "entities": 0}
        self._stopping = False

    # ---------- 初始化 ----------

    def setup(self) -> None:
        log_level = str(self.options.get("log_level", "info")).upper()
        logging.basicConfig(
            level=getattr(logging, log_level, logging.INFO),
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )
        node_id = str(self.options.get("device_name_prefix", "") or "aqara")

        self.mqtt = MqttBridge(
            host=str(opt(self.options, "mqtt_host", "core-mosquitto", "MQTT_HOST")),
            port=int(opt(self.options, "mqtt_port", 1883, "MQTT_PORT")),
            user=str(opt(self.options, "mqtt_user", "", "MQTT_USER")),
            password=str(opt(self.options, "mqtt_password", "", "MQTT_PASSWORD")),
            tls=bool(self.options.get("mqtt_tls", False)),
            prefix=str(self.options.get("discovery_prefix", "homeassistant")),
            node_id=node_id,
            loop=self.loop,
            command_callback=self.handle_command,
        )
        self.web = AuthServer(
            cloud=self.cloud,
            port=int(os.environ.get("INGRESS_PORT", 8099)),
            stats_provider=lambda: dict(self._stats),
            on_login=self.on_login,
            on_logout=self.on_logout,
            on_resync=self.sync,
        )
        self.push = PushListener(
            app_id=self.cloud.app_id,
            app_key=self.cloud.app_key,
            key_id=self.cloud.key_id,
            loop=self.loop,
            callback=self.handle_push,
        )

    async def start(self) -> None:
        await self.web.start()
        self.mqtt.connect()

        if self.cloud.is_logged_in:
            try:
                await self.sync()
            except Exception as exc:
                LOGGER.exception("Initial sync failed: %s", exc)
        else:
            LOGGER.info("No token found. Open the add-on Web UI to login with Aqara account.")

        self.tasks = [
            asyncio.create_task(self.poll_loop(), name="aqara-poll"),
            asyncio.create_task(self.token_loop(), name="aqara-token"),
        ]
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                self.loop.add_signal_handler(sig, lambda: asyncio.create_task(self.stop()))
            except NotImplementedError:
                pass

    async def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        LOGGER.info("Shutting down…")
        for task in self.tasks:
            task.cancel()
        self.push.stop()
        self.mqtt.disconnect()
        await self.web.stop()
        await self.session.close()
        LOGGER.info("Stopped.")

    # ---------- 同步 ----------

    async def sync(self) -> None:
        if not self.cloud.is_logged_in:
            raise RuntimeError("未登录，请先通过 Web UI 授权")
        async with self._sync_lock:
            LOGGER.info("Syncing devices from Aqara cloud…")
            devices = await discover_devices(self.cloud)
            include = list(self.options.get("include_resource_patterns", []) or [])
            exclude = list(self.options.get("exclude_resource_patterns", []) or [])
            await build_all_entities(devices, self.cloud, include, exclude)

            self.mqtt.register_devices(devices)
            self.mqtt.publish_all_states()
            self._stats = {
                "devices": len(devices),
                "entities": sum(len(d.entities) for d in devices),
            }

            # 订阅资源推送（需在开发者后台开启 MQ 消息推送 + 全订阅）
            if self.options.get("enable_push", True):
                for dev in devices:
                    ids = [r.resource_id for r in dev.resources.values()]
                    if not ids:
                        continue
                    try:
                        await self.cloud.subscribe(dev.did, ids)
                    except Exception as exc:
                        LOGGER.debug("subscribe %s failed: %s", dev.did, exc)
                if not self.push._started:
                    self.push.start()

            LOGGER.info(
                "Sync done: %s devices / %s entities",
                self._stats["devices"], self._stats["entities"],
            )

    async def on_login(self) -> None:
        LOGGER.info("Login successful, starting initial sync…")
        try:
            await self.sync()
        except Exception as exc:
            LOGGER.exception("Sync after login failed: %s", exc)

    def on_logout(self) -> None:
        LOGGER.info("Logged out; clearing entities")
        for did, dev in list(self.mqtt.devices.items()):
            self.mqtt.remove_discovery(did, dev.entities)
        self.mqtt.devices = {}
        self._stats = {"devices": 0, "entities": 0}

    # ---------- 命令 / 推送 ----------

    async def handle_command(
        self, did: str, resource_id: str, value: Any, key: str
    ) -> None:
        dev = self.mqtt.devices.get(did)
        if not dev:
            return
        spec = next((s for s in dev.entities if s.key == key), None)
        if not spec:
            return
        try:
            await self.cloud.write_resource(did, resource_id, value)
            res = dev.resources.get(resource_id)
            if res:
                res.value = value
            self.mqtt.publish_state(did, spec, value)
            LOGGER.info("Command did=%s res=%s value=%s", did, resource_id, value)
        except Exception as exc:
            LOGGER.error("Command failed did=%s res=%s: %s", did, resource_id, exc)

    async def handle_push(self, msg: Dict[str, Any]) -> None:
        try:
            if msg.get("msgType"):
                for item in msg.get("data", []) or []:
                    did = str(item.get("subjectId", ""))
                    rid = str(item.get("resourceId", ""))
                    value = item.get("value")
                    dev = self.mqtt.devices.get(did)
                    if not dev:
                        continue
                    res = dev.resources.get(rid)
                    if res:
                        res.value = value
                    for spec in dev.entities:
                        if spec.resource_id == rid:
                            self.mqtt.publish_state(did, spec, value)
            elif msg.get("eventType"):
                et = str(msg.get("eventType"))
                if et in ("gateway_bind", "subdevice_bind", "gateway_unbind", "unbind_sub_gw"):
                    LOGGER.info("Device topology changed (%s), resyncing…", et)
                    await self.sync()
        except Exception as exc:
            LOGGER.exception("Push handling failed: %s", exc)

    # ---------- 后台任务 ----------

    async def poll_loop(self) -> None:
        interval = max(10, int(self.options.get("poll_interval", 60)))
        while not self._stopping:
            try:
                await asyncio.sleep(interval)
                if not self.cloud.is_logged_in or not self.mqtt.devices:
                    continue
                for did, dev in list(self.mqtt.devices.items()):
                    ids = [r.resource_id for r in dev.resources.values()]
                    for i in range(0, len(ids), 50):
                        batch = ids[i : i + 50]
                        try:
                            values = await self.cloud.query_resource_values(did, batch)
                        except Exception as exc:
                            LOGGER.debug("Poll failed for %s: %s", did, exc)
                            continue
                        for item in values:
                            rid = str(item.get("resourceId", ""))
                            value = item.get("value")
                            res = dev.resources.get(rid)
                            if res and res.value != value:
                                res.value = value
                                for spec in dev.entities:
                                    if spec.resource_id == rid:
                                        self.mqtt.publish_state(did, spec, value)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                LOGGER.exception("Poll loop error: %s", exc)

    async def token_loop(self) -> None:
        while not self._stopping:
            try:
                await asyncio.sleep(60)
                if not self.cloud.is_logged_in or not self.cloud.expires_at:
                    continue
                remaining = self.cloud.expires_at - time.time()
                if remaining < 3600 and self.cloud.refresh_token:
                    LOGGER.info("Token expires in %ss, refreshing…", int(remaining))
                    await self.cloud.refresh_token_now()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                LOGGER.exception("Token loop error: %s", exc)


async def main() -> None:
    bridge = Bridge()
    bridge.setup()
    await bridge.start()
    while not bridge._stopping:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    finally:
        sys.exit(0)
