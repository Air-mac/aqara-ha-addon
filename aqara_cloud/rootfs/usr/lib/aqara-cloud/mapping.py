"""资源 -> HA 实体的语义映射。

设计目标：不按设备型号做白名单（那会阉割设备），而是按资源本身的含义做映射：
  1. 用户自定义 /data/resource_profiles.yaml 优先
  2. 资源名称关键词（中英文）
  3. 资源 ID 规则（Aqara 的 "service.instance.property" 编号）
  4. 兜底：任何未识别资源也会生成一个可读 sensor / 可写 number，绝不丢弃
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import yaml

from models import EntitySpec, Resource

_LOGGER = logging.getLogger("aqara.mapping")

PROFILES_FILE = "/data/resource_profiles.yaml"

# (匹配类型, 匹配值, 实体模板)
# 匹配类型: name_kw (资源名包含), id_prefix (resource_id 以之开头), id_regex
RULES: List[Tuple[str, str, Dict[str, Any]]] = [
    # ---------- 开关 / 插座 ----------
    ("name_kw", "toggle", {"platform": "switch", "payload_on": "1", "payload_off": "0"}),
    ("name_kw", "开关", {"platform": "switch", "payload_on": "1", "payload_off": "0"}),
    ("name_kw", "outlet", {"platform": "switch", "payload_on": "1", "payload_off": "0"}),
    ("id_prefix", "4.1.85", {"platform": "switch"}),
    ("id_prefix", "4.2.85", {"platform": "switch"}),
    ("id_prefix", "4.3.85", {"platform": "switch"}),
    ("id_prefix", "4.4.85", {"platform": "switch"}),
    ("id_regex", r"^4\.\d+\.85$", {"platform": "switch"}),

    # ---------- 灯 ----------
    ("name_kw", "brightness", {"platform": "number", "transform": "percent", "min_value": 0, "max_value": 100, "step": 1}),
    ("name_kw", "亮度", {"platform": "number", "transform": "percent", "min_value": 0, "max_value": 100, "step": 1}),
    ("name_kw", "color_temp", {"platform": "number", "min_value": 1700, "max_value": 6500, "step": 100, "transform": "kelvin"}),
    ("name_kw", "色温", {"platform": "number", "min_value": 1700, "max_value": 6500, "step": 100, "transform": "kelvin"}),
    ("name_kw", "color", {"platform": "number", "transform": "rgb"}),
    ("name_kw", "颜色", {"platform": "number", "transform": "rgb"}),
    ("id_prefix", "14.7.111", {"platform": "switch"}),
    ("id_prefix", "14.7.1006", {"platform": "number", "transform": "percent"}),
    ("id_prefix", "14.7.1005", {"platform": "number", "transform": "kelvin"}),
    ("id_prefix", "14.7.85", {"platform": "number", "transform": "rgb"}),

    # ---------- 窗帘 ----------
    ("name_kw", "position", {"platform": "number", "transform": "percent", "min_value": 0, "max_value": 100, "step": 1}),
    ("name_kw", "窗帘", {"platform": "number", "transform": "percent", "min_value": 0, "max_value": 100, "step": 1}),
    ("name_kw", "curtain", {"platform": "number", "transform": "percent"}),

    # ---------- 环境传感器 ----------
    ("name_kw", "temperature", {"platform": "sensor", "device_class": "temperature", "unit": "°C", "transform": "x0.01"}),
    ("name_kw", "温度", {"platform": "sensor", "device_class": "temperature", "unit": "°C", "transform": "x0.01"}),
    ("name_kw", "humidity", {"platform": "sensor", "device_class": "humidity", "unit": "%", "transform": "x0.01"}),
    ("name_kw", "湿度", {"platform": "sensor", "device_class": "humidity", "unit": "%", "transform": "x0.01"}),
    ("name_kw", "illuminance", {"platform": "sensor", "device_class": "illuminance", "unit": "lx"}),
    ("name_kw", "光照", {"platform": "sensor", "device_class": "illuminance", "unit": "lx"}),
    ("name_kw", "lux", {"platform": "sensor", "device_class": "illuminance", "unit": "lx"}),
    ("name_kw", "pressure", {"platform": "sensor", "device_class": "pressure", "unit": "Pa"}),
    ("name_kw", "气压", {"platform": "sensor", "device_class": "pressure", "unit": "Pa"}),
    ("name_kw", "power", {"platform": "sensor", "device_class": "power", "unit": "W", "transform": "x0.01"}),
    ("name_kw", "功率", {"platform": "sensor", "device_class": "power", "unit": "W", "transform": "x0.01"}),
    ("name_kw", "energy", {"platform": "sensor", "device_class": "energy", "state_class": "total_increasing", "unit": "kWh", "transform": "x0.001"}),
    ("name_kw", "电量", {"platform": "sensor", "device_class": "energy", "state_class": "total_increasing", "unit": "kWh", "transform": "x0.001"}),
    ("name_kw", "voltage", {"platform": "sensor", "device_class": "voltage", "unit": "V", "transform": "x0.001", "category": "diagnostic"}),
    ("name_kw", "电压", {"platform": "sensor", "device_class": "voltage", "unit": "V", "transform": "x0.001", "category": "diagnostic"}),
    ("name_kw", "current", {"platform": "sensor", "device_class": "current", "unit": "A", "transform": "x0.001"}),
    ("name_kw", "电流", {"platform": "sensor", "device_class": "current", "unit": "A", "transform": "x0.001"}),
    ("name_kw", "co2", {"platform": "sensor", "device_class": "carbon_dioxide", "unit": "ppm"}),
    ("name_kw", "pm2.5", {"platform": "sensor", "device_class": "pm25", "unit": "µg/m³"}),
    ("name_kw", "tvoc", {"platform": "sensor", "unit": "ppb"}),
    ("name_kw", "formaldehyde", {"platform": "sensor", "unit": "mg/m³"}),
    ("name_kw", "甲醛", {"platform": "sensor", "unit": "mg/m³"}),
    ("name_kw", "noise", {"platform": "sensor", "device_class": "sound_pressure", "unit": "dB"}),
    ("id_prefix", "0.1.85", {"platform": "sensor", "device_class": "temperature", "unit": "°C", "transform": "x0.01"}),
    ("id_prefix", "0.2.85", {"platform": "sensor", "device_class": "humidity", "unit": "%", "transform": "x0.01"}),
    ("id_prefix", "0.3.85", {"platform": "sensor", "device_class": "illuminance", "unit": "lx"}),
    ("id_prefix", "0.12.85", {"platform": "sensor", "device_class": "power", "unit": "W", "transform": "x0.01"}),
    ("id_prefix", "0.13.85", {"platform": "sensor", "device_class": "energy", "state_class": "total_increasing", "unit": "kWh", "transform": "x0.001"}),

    # ---------- 电池 / 信号（诊断） ----------
    ("name_kw", "battery", {"platform": "sensor", "device_class": "battery", "unit": "%", "category": "diagnostic"}),
    ("name_kw", "电池", {"platform": "sensor", "device_class": "battery", "unit": "%", "category": "diagnostic"}),
    ("name_kw", "lqi", {"platform": "sensor", "device_class": "signal_strength", "unit": "dBm", "category": "diagnostic"}),
    ("name_kw", "信号", {"platform": "sensor", "device_class": "signal_strength", "category": "diagnostic"}),
    ("id_prefix", "8.0.2007", {"platform": "sensor", "device_class": "signal_strength", "category": "diagnostic"}),
    ("id_prefix", "8.0.2001", {"platform": "sensor", "device_class": "voltage", "unit": "V", "transform": "x0.001", "category": "diagnostic"}),

    # ---------- 二进制传感器 ----------
    ("name_kw", "motion", {"platform": "binary_sensor", "device_class": "motion"}),
    ("name_kw", "人体", {"platform": "binary_sensor", "device_class": "motion"}),
    ("name_kw", "occupancy", {"platform": "binary_sensor", "device_class": "occupancy"}),
    ("name_kw", "有人", {"platform": "binary_sensor", "device_class": "occupancy"}),
    ("name_kw", "contact", {"platform": "binary_sensor", "device_class": "door"}),
    ("name_kw", "门窗", {"platform": "binary_sensor", "device_class": "door"}),
    ("name_kw", "door", {"platform": "binary_sensor", "device_class": "door"}),
    ("name_kw", "water", {"platform": "binary_sensor", "device_class": "moisture"}),
    ("name_kw", "水浸", {"platform": "binary_sensor", "device_class": "moisture"}),
    ("name_kw", "smoke", {"platform": "binary_sensor", "device_class": "smoke"}),
    ("name_kw", "烟雾", {"platform": "binary_sensor", "device_class": "smoke"}),
    ("name_kw", "gas", {"platform": "binary_sensor", "device_class": "gas"}),
    ("name_kw", "燃气", {"platform": "binary_sensor", "device_class": "gas"}),
    ("id_prefix", "3.1.85", {"platform": "binary_sensor", "device_class": "door"}),
    ("id_prefix", "13.1.85", {"platform": "binary_sensor", "device_class": "motion"}),

    # ---------- 事件 ----------
    ("name_kw", "event", {"platform": "event"}),
    ("name_kw", "事件", {"platform": "event"}),
    ("name_kw", "click", {"platform": "event"}),
    ("name_kw", "单击", {"platform": "event"}),
    ("name_kw", "double", {"platform": "event"}),
    ("name_kw", "双击", {"platform": "event"}),

    # ---------- 空调 / 温控 ----------
    ("name_kw", "target_temp", {"platform": "number", "device_class": "temperature", "unit": "°C", "min_value": 16, "max_value": 30, "step": 0.5, "transform": "x0.01"}),
    ("name_kw", "设定温度", {"platform": "number", "device_class": "temperature", "unit": "°C", "min_value": 16, "max_value": 30, "step": 0.5, "transform": "x0.01"}),
    ("name_kw", "mode", {"platform": "select"}),
    ("name_kw", "模式", {"platform": "select"}),
    ("name_kw", "fan", {"platform": "select"}),
    ("name_kw", "风速", {"platform": "select"}),
]


def load_user_profiles() -> List[Dict[str, Any]]:
    """加载用户自定义映射规则。"""
    if not os.path.exists(PROFILES_FILE):
        return []
    try:
        with open(PROFILES_FILE, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or []
        if isinstance(data, dict):
            data = data.get("rules", [])
        if not isinstance(data, list):
            return []
        _LOGGER.info("Loaded %s user resource profiles", len(data))
        return data
    except Exception as exc:
        _LOGGER.warning("Failed to load resource profiles: %s", exc)
        return []


def _match(rule: Dict[str, Any], resource: Resource) -> bool:
    match_type = rule.get("match", "name_kw")
    pattern = str(rule.get("value", ""))
    if not pattern:
        return False
    try:
        if match_type == "name_kw":
            return pattern.lower() in (resource.name or "").lower()
        if match_type == "id_prefix":
            return resource.resource_id.startswith(pattern)
        if match_type == "id_regex":
            return re.search(pattern, resource.resource_id) is not None
    except Exception:
        return False
    return False


def match_template(resource: Resource, user_rules: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按优先级匹配规则，返回实体模板。"""
    for rule in user_rules:
        if _match(rule, resource):
            return {k: v for k, v in rule.items() if k not in ("match", "value")}
    for match_type, value, template in RULES:
        if _match({"match": match_type, "value": value}, resource):
            return dict(template)
    return {}


def _sanitize(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9_-]+", "_", text or "")
    return text.strip("_").lower() or "resource"


def infer_value_type(resource: Resource) -> str:
    if resource.value_type:
        return resource.value_type
    v = resource.value
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "float" if isinstance(v, float) or "." in str(v) else "int"
    s = str(v or "").strip().lower()
    if s in ("0", "1", "true", "false", "on", "off", "open", "close"):
        return "bool"
    if re.fullmatch(r"-?\d+", s):
        return "int"
    if re.fullmatch(r"-?\d+\.\d+", s):
        return "float"
    if resource.is_event:
        return "event"
    return "string"


def build_entity_specs(
    device_res_id: str,
    device_name: str,
    resources: List[Resource],
    user_rules: Optional[List[Dict[str, Any]]] = None,
) -> List[EntitySpec]:
    """把设备的全部资源映射为实体规格，不做任何白名单过滤。"""
    user_rules = user_rules if user_rules is not None else load_user_profiles()
    specs: List[EntitySpec] = []

    # 同名资源去重（多通道同资源号由调用方传入不同 resource_id）
    seen_keys: Dict[str, int] = {}

    for res in resources:
        template = match_template(res, user_rules)
        vtype = infer_value_type(res)
        platform = template.get("platform", "")
        raw_name = res.name or res.resource_id

        # 兜底规则：绝不让任何资源消失
        if not platform:
            if res.is_event or vtype == "event":
                platform = "event"
            elif res.writable and vtype in ("bool", "int", "float", "string"):
                platform = "number" if vtype in ("int", "float") else "text"
            elif vtype == "bool":
                platform = "binary_sensor"
            else:
                platform = "sensor"

        # 可写资源强制升级为可控实体
        if res.writable and platform in ("sensor", "binary_sensor"):
            platform = "number" if vtype in ("int", "float") else "text"

        # 事件资源强制为 event
        if res.is_event:
            platform = "event"

        key = _sanitize(raw_name) or _sanitize(res.resource_id.replace(".", "_"))
        base_key = f"{key}_{res.resource_id.replace('.', '_')}"
        seen_keys[base_key] = seen_keys.get(base_key, 0) + 1
        if seen_keys[base_key] > 1:
            base_key = f"{base_key}_{seen_keys[base_key]}"

        spec = EntitySpec(
            key=base_key,
            name=str(raw_name),
            platform=platform,
            resource_id=res.resource_id,
            device_class=str(template.get("device_class", "")),
            state_class=str(template.get("state_class", "")),
            unit=str(template.get("unit", "")),
            icon=str(template.get("icon", "")),
            value_type=vtype,
            writable=res.writable,
            readable=res.readable,
            category=str(template.get("category", "")),
            transform=str(template.get("transform", "")),
            options=list(template.get("options", res.options) or []),
            min_value=template.get("min_value", res.min_value),
            max_value=template.get("max_value", res.max_value),
            step=template.get("step"),
            payload_on=template.get("payload_on", "1"),
            payload_off=template.get("payload_off", "0"),
            extra={k: v for k, v in template.items() if k not in (
                "platform", "device_class", "state_class", "unit", "icon",
                "category", "transform", "options", "min_value", "max_value",
                "step", "payload_on", "payload_off",
            )},
        )

        # select 需要选项
        if platform == "select" and not spec.options:
            spec.options = ["auto", "cool", "heat", "dry", "fan_only", "off"]

        specs.append(spec)

    return specs
