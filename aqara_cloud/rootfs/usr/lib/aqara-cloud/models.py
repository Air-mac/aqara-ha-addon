"""数据模型：设备、资源、实体规格。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Resource:
    """设备的一个资源（属性/事件）。"""

    resource_id: str
    name: str = ""
    value: Any = None
    value_type: str = ""          # bool / int / float / string / enum / event
    access: str = ""              # read / write / readwrite / event
    unit: str = ""
    min_value: Any = None
    max_value: Any = None
    options: List[Any] = field(default_factory=list)
    description: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def readable(self) -> bool:
        a = self.access.lower()
        return "read" in a or a in ("", "r")

    @property
    def writable(self) -> bool:
        a = self.access.lower()
        return "write" in a or a in ("w", "rw")

    @property
    def is_event(self) -> bool:
        return self.access.lower() == "event" or self.value_type.lower() == "event"


@dataclass
class EntitySpec:
    """由资源推断出的 HA MQTT Discovery 实体规格。"""

    key: str                      # 实体唯一后缀（含通道）
    name: str
    platform: str                 # sensor / binary_sensor / switch / light / cover / number / select / button / event / climate
    resource_id: str
    device_class: str = ""
    state_class: str = ""
    unit: str = ""
    icon: str = ""
    value_type: str = ""
    writable: bool = False
    readable: bool = True
    category: str = ""            # diagnostic / config / ""
    transform: str = ""           # 值变换：x100 / x0.01 / /10 / bool / onoff / percent / kelvin_to_mireds ...
    options: List[Any] = field(default_factory=list)
    min_value: Any = None
    max_value: Any = None
    step: Any = None
    payload_on: Any = "1"
    payload_off: Any = "0"
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Device:
    """Aqara 设备（网关或子设备）。"""

    did: str
    model: str
    name: str
    model_type: int = 0
    parent_did: str = ""
    position_id: str = ""
    position_name: str = ""
    firmware_version: str = ""
    state: str = ""
    online: bool = True
    manufacturer: str = "Aqara"
    resources: Dict[str, Resource] = field(default_factory=dict)
    entities: List[EntitySpec] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: Dict[str, Any]) -> "Device":
        did = str(data.get("did", ""))
        model = str(data.get("model", ""))
        name = data.get("deviceName") or data.get("name") or did
        return cls(
            did=did,
            model=model,
            name=str(name),
            model_type=int(data.get("modelType", 0) or 0),
            parent_did=str(data.get("parentDid", "") or ""),
            position_id=str(data.get("positionId", "") or ""),
            firmware_version=str(data.get("firmwareVersion", "") or ""),
            state=str(data.get("state", "") or ""),
            online=str(data.get("state", "online")).lower() in ("online", "1", "true"),
            raw=data,
        )

    def add_resource(self, resource: Resource) -> None:
        self.resources[resource.resource_id] = resource
