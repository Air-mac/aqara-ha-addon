"""MQTT Discovery 桥接：把 Aqara 资源作为 HA 原生实体发布，并接收控制命令。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import ssl
from typing import Any, Callable, Dict, List, Optional

import paho.mqtt.client as mqtt

from models import Device, EntitySpec, Resource

_LOGGER = logging.getLogger("aqara.mqtt")


def apply_transform(value: Any, transform: str) -> Any:
    """把 Aqara 资源原始值转换为 HA 实体状态值。"""
    if value is None:
        return None
    try:
        if transform == "x0.01":
            return round(float(value) / 100.0, 3)
        if transform == "x0.001":
            return round(float(value) / 1000.0, 4)
        if transform == "x100":
            return round(float(value) * 100, 2)
        if transform == "x10":
            return round(float(value) * 10, 2)
        if transform == "/10":
            return round(float(value) / 10.0, 3)
        if transform == "bool":
            return "ON" if str(value).lower() in ("1", "true", "on", "yes") else "OFF"
        if transform == "onoff":
            return "on" if str(value).lower() in ("1", "true", "on", "yes") else "off"
        if transform == "percent":
            v = max(0, min(100, int(float(value))))
            return v
        if transform == "kelvin":
            return int(float(value))
        if transform == "rgb":
            return value
    except (ValueError, TypeError) as exc:
        _LOGGER.debug("transform %s failed for %s: %s", transform, value, exc)
    return value


def reverse_transform(value: Any, transform: str) -> Any:
    """把 HA 命令值转换回 Aqara 资源值。"""
    try:
        if transform == "x0.01":
            return str(int(round(float(value) * 100)))
        if transform == "x0.001":
            return str(int(round(float(value) * 1000)))
        if transform == "x100":
            return str(int(round(float(value) / 100)))
        if transform == "x10":
            return str(int(round(float(value) / 10)))
        if transform == "percent":
            return str(int(float(value)))
        if transform == "bool":
            return "1" if str(value).upper() in ("ON", "TRUE", "1") else "0"
        if transform == "onoff":
            return "1" if str(value).lower() in ("on", "true", "1") else "0"
    except (ValueError, TypeError):
        pass
    return value


class MqttBridge:
    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        tls: bool,
        prefix: str,
        node_id: str,
        loop: asyncio.AbstractEventLoop,
        command_callback: Callable[[str, str, str, Any], None],
    ):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.tls = tls
        self.prefix = prefix.strip("/") or "homeassistant"
        self.node_id = node_id
        self.loop = loop
        self.command_callback = command_callback

        self.devices: Dict[str, Device] = {}
        self.client = mqtt.Client(client_id=f"aqara_cloud_{node_id}_{id(self) % 100000}")
        if user:
            self.client.username_pw_set(user, password or None)
        if tls:
            self.client.tls_set(cert_reqs=ssl.CERT_NONE)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect
        self._connected = False

    # ---------- 主题 ----------

    def _base_topic(self, did: str, key: str) -> str:
        return f"aqara_cloud/{self.node_id}/{did}/{key}"

    def state_topic(self, did: str, key: str) -> str:
        return self._base_topic(did, key) + "/state"

    def command_topic(self, did: str, key: str) -> str:
        return self._base_topic(did, key) + "/command"

    def config_topic(self, did: str, key: str) -> str:
        return f"{self.prefix}/{self.node_id}/{did}_{key}/config"

    # ---------- 连接 ----------

    def connect(self) -> None:
        _LOGGER.info("Connecting MQTT broker %s:%s", self.host, self.port)
        self.client.connect_async(self.host, self.port, keepalive=60)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, rc) -> None:
        if rc != 0:
            _LOGGER.error("MQTT connect failed rc=%s", rc)
            return
        self._connected = True
        _LOGGER.info("MQTT connected")
        # 订阅所有可控实体的命令主题
        topics = []
        for did, dev in self.devices.items():
            for spec in dev.entities:
                if spec.writable:
                    topics.append(self.command_topic(did, spec.key))
        if topics:
            self.client.subscribe([(t, 0) for t in topics])
            _LOGGER.debug("Subscribed %s command topics", len(topics))
        # HA 重启后需重发 discovery 与状态
        self.republish_all()

    def _on_disconnect(self, client, userdata, rc) -> None:
        self._connected = False
        _LOGGER.warning("MQTT disconnected rc=%s; will reconnect", rc)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            parts = msg.topic.split("/")
            # aqara_cloud/<node>/<did>/<key>/command
            if len(parts) < 6 or parts[-1] != "command":
                return
            did, key = parts[3], parts[4]
            payload = msg.payload.decode("utf-8", "replace")
            dev = self.devices.get(did)
            if not dev:
                return
            spec = next((s for s in dev.entities if s.key == key), None)
            if not spec:
                return
            value = reverse_transform(payload, spec.transform)
            asyncio.run_coroutine_threadsafe(
                self.command_callback(did, spec.resource_id, value, spec.key), self.loop
            )
        except Exception as exc:
            _LOGGER.exception("MQTT command handling failed: %s", exc)

    # ---------- Discovery ----------

    def device_info(self, dev: Device) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "identifiers": [f"aqara_{dev.did}"],
            "name": dev.name,
            "model": dev.model,
            "manufacturer": dev.manufacturer or "Aqara",
        }
        if dev.firmware_version:
            info["sw_version"] = dev.firmware_version
        if dev.position_name:
            info["suggested_area"] = dev.position_name
        if dev.parent_did:
            info["via_device"] = f"aqara_{dev.parent_did}"
        return info

    def build_config(self, dev: Device, spec: EntitySpec) -> Dict[str, Any]:
        st = self.state_topic(dev.did, spec.key)
        cfg: Dict[str, Any] = {
            "name": f"{dev.name} {spec.name}",
            "unique_id": f"aqara_{dev.did}_{spec.key}",
            "state_topic": st,
            "device": self.device_info(dev),
            "availability_topic": f"aqara_cloud/{self.node_id}/status",
            "payload_available": "online",
            "payload_not_available": "offline",
        }
        if spec.icon:
            cfg["icon"] = spec.icon
        if spec.category:
            cfg["entity_category"] = spec.category
        if spec.device_class:
            cfg["device_class"] = spec.device_class
        if spec.state_class:
            cfg["state_class"] = spec.state_class
        if spec.unit:
            cfg["unit_of_measurement"] = spec.unit

        p = spec.platform
        if p == "switch":
            cfg.update({
                "command_topic": self.command_topic(dev.did, spec.key),
                "payload_on": str(spec.payload_on),
                "payload_off": str(spec.payload_off),
                "state_on": "ON",
                "state_off": "OFF",
            })
        elif p == "light":
            cfg.update({
                "command_topic": self.command_topic(dev.did, spec.key),
                "payload_on": "ON",
                "payload_off": "OFF",
                "state_topic": st,
                "brightness_state_topic": st,
                "brightness_command_topic": self.command_topic(dev.did, spec.key),
                "color_temp_state_topic": st,
                "color_temp_command_topic": self.command_topic(dev.did, spec.key),
                "rgb_state_topic": st,
                "rgb_command_topic": self.command_topic(dev.did, spec.key),
            })
        elif p == "binary_sensor":
            cfg.update({"payload_on": "ON", "payload_off": "OFF"})
        elif p == "number":
            cfg.update({
                "command_topic": self.command_topic(dev.did, spec.key),
                "min": spec.min_value if spec.min_value is not None else 0,
                "max": spec.max_value if spec.max_value is not None else 100,
                "step": spec.step if spec.step is not None else 1,
                "mode": "box",
            })
        elif p == "select":
            cfg.update({
                "command_topic": self.command_topic(dev.did, spec.key),
                "options": [str(o) for o in spec.options],
            })
        elif p == "text":
            cfg.update({"command_topic": self.command_topic(dev.did, spec.key)})
        elif p == "event":
            cfg.update({
                "event_types": [str(o) for o in spec.options] or ["triggered"],
                "source_type": "device",
            })
        elif p == "cover":
            cfg.update({
                "command_topic": self.command_topic(dev.did, spec.key),
                "position_topic": st,
                "set_position_topic": self.command_topic(dev.did, spec.key),
                "payload_open": "OPEN",
                "payload_close": "CLOSE",
                "payload_stop": "STOP",
                "state_open": "open",
                "state_closed": "closed",
            })
        elif p == "button":
            cfg.update({"command_topic": self.command_topic(dev.did, spec.key)})
        elif p == "climate":
            cfg.update({
                "current_temperature_topic": st,
                "temperature_command_topic": self.command_topic(dev.did, spec.key),
                "mode_command_topic": self.command_topic(dev.did, spec.key),
                "fan_mode_command_topic": self.command_topic(dev.did, spec.key),
                "min_temp": 16,
                "max_temp": 30,
                "temp_step": 0.5,
                "modes": ["auto", "cool", "heat", "dry", "fan_only", "off"],
            })
        return cfg

    def publish_discovery(self, dev: Device, spec: EntitySpec) -> None:
        cfg = self.build_config(dev, spec)
        self.client.publish(
            self.config_topic(dev.did, spec.key),
            json.dumps(cfg, ensure_ascii=False),
            qos=0,
            retain=True,
        )

    def remove_discovery(self, did: str, specs: List[EntitySpec]) -> None:
        for spec in specs:
            self.client.publish(self.config_topic(did, spec.key), "", qos=0, retain=True)

    def republish_all(self) -> None:
        for dev in self.devices.values():
            for spec in dev.entities:
                self.publish_discovery(dev, spec)
        self.client.publish(
            f"aqara_cloud/{self.node_id}/status", "online", qos=0, retain=True
        )

    def register_devices(self, devices: List[Device]) -> None:
        self.devices = {d.did: d for d in devices}
        topics = []
        for did, dev in self.devices.items():
            for spec in dev.entities:
                if spec.writable:
                    topics.append(self.command_topic(did, spec.key))
        if self._connected and topics:
            self.client.subscribe([(t, 0) for t in topics])
        self.republish_all()

    # ---------- 状态 ----------

    def publish_state(self, did: str, spec: EntitySpec, raw_value: Any) -> None:
        dev = self.devices.get(did)
        if not dev:
            return
        value = apply_transform(raw_value, spec.transform)
        p = spec.platform
        if p in ("switch", "binary_sensor"):
            state = "ON" if str(raw_value).lower() in ("1", "true", "on", "yes") else "OFF"
        elif p in ("event",):
            state = str(raw_value)
        elif p == "cover":
            state = "open" if str(raw_value) not in ("0", "closed") else "closed"
        elif p == "light":
            state = "ON" if str(raw_value).lower() in ("1", "true", "on") else "OFF"
        else:
            state = value
        self.client.publish(
            self.state_topic(did, spec.key),
            json.dumps(state, ensure_ascii=False) if isinstance(state, (dict, list)) else str(state),
            qos=0,
            retain=True,
        )

    def publish_event(self, did: str, spec: EntitySpec, event_type: str) -> None:
        payload = json.dumps({"event_type": event_type}, ensure_ascii=False)
        self.client.publish(self.state_topic(did, spec.key), payload, qos=0, retain=False)

    def publish_all_states(self) -> None:
        for did, dev in self.devices.items():
            for spec in dev.entities:
                res = dev.resources.get(spec.resource_id)
                if res and res.value is not None:
                    self.publish_state(did, spec, res.value)

    def disconnect(self) -> None:
        try:
            self.client.publish(
                f"aqara_cloud/{self.node_id}/status", "offline", qos=0, retain=True
            )
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass
