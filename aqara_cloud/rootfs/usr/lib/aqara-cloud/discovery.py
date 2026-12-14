"""设备与资源发现：把账号下的设备、资源、当前值全量拉取并构建实体规格。"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from aqara_api import AqaraCloud
from mapping import build_entity_specs, load_user_profiles
from models import Device, EntitySpec, Resource

_LOGGER = logging.getLogger("aqara.discovery")


def _flatten_resource_defs(obj: Any) -> List[Dict[str, Any]]:
    """递归提取所有含 resourceId 的字典——兼容官方 API 各种返回结构。"""
    found: List[Dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "resourceId" in node or "resource_id" in node:
                found.append(node)
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(obj)
    return found


def _pick(d: Dict[str, Any], *keys: str, default: Any = "") -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _parse_names(raw: Any) -> Dict[str, str]:
    """把 query.resource.name 的返回统一成 {resourceId: name}。"""
    out: Dict[str, str] = {}
    if isinstance(raw, dict):
        # {"4.1.85": "开关", ...}
        for k, v in raw.items():
            if "." in str(k):
                out[str(k)] = str(v)
        # {"resources": [...]}
        for key in ("resources", "data", "resourceNames", "result"):
            if key in raw:
                out.update(_parse_names(raw[key]))
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                rid = _pick(item, "resourceId", "resource_id", "id")
                name = _pick(item, "resourceName", "resource_name", "name", "displayName")
                if rid:
                    out[str(rid)] = str(name)
                else:
                    out.update(_parse_names(item))
    return out


async def discover_devices(cloud: AqaraCloud) -> List[Device]:
    """拉取全部设备并补全位置名。"""
    raw_devices = await cloud.query_devices()
    positions = await cloud.query_positions(
        [d.get("positionId") for d in raw_devices if d.get("positionId")]
    )
    devices: List[Device] = []
    for item in raw_devices:
        dev = Device.from_api(item)
        dev.position_name = positions.get(dev.position_id, "")
        if dev.parent_did and not dev.name:
            dev.name = f"{dev.parent_did}_{dev.did[-4:]}"
        devices.append(dev)
    _LOGGER.info("Discovered %s devices from Aqara cloud", len(devices))
    return devices


async def enrich_resources(
    cloud: AqaraCloud,
    device: Device,
    name_map: Optional[Dict[str, str]] = None,
    info_cache: Optional[Dict[str, Any]] = None,
) -> List[Resource]:
    """为一个设备拉取全部开放资源、名称、当前值。"""
    model = device.model
    if info_cache is not None and model in info_cache:
        info = info_cache[model]
    else:
        try:
            info = await cloud.query_resource_info(model)
        except Exception as exc:
            _LOGGER.warning("query.resource.info(%s) failed: %s", model, exc)
            info = []
        if info_cache is not None:
            info_cache[model] = info

    defs = _flatten_resource_defs(info)
    # 名称映射：优先用设备级 name_map，其次用资源定义里的名字
    names = dict(name_map or {})

    resources: List[Resource] = []
    for d in defs:
        rid = str(_pick(d, "resourceId", "resource_id", "id"))
        if not rid:
            continue
        rname = str(
            _pick(
                d,
                "resourceName",
                "resource_name",
                "name",
                "displayName",
                "description",
                default=names.get(rid, rid),
            )
        )
        # 名称映射（若 query.resource.name 有更友好的名字，覆盖）
        if rid in names and names[rid]:
            rname = names[rid]

        access = str(_pick(d, "access", "permission", "accessMode", default="readwrite"))
        vtype = str(_pick(d, "valueType", "value_type", "dataType", "type", default=""))
        unit = str(_pick(d, "unit", "unitOfMeasurement", default=""))
        options = _pick(d, "options", "enumValues", "valueRange", default=[])
        if isinstance(options, dict):
            options = list(options.values())

        res = Resource(
            resource_id=rid,
            name=rname,
            value_type=vtype,
            access=access,
            unit=unit,
            min_value=_pick(d, "minValue", "min", default=None),
            max_value=_pick(d, "maxValue", "max", default=None),
            options=options if isinstance(options, list) else [],
            description=str(_pick(d, "description", default="")),
            raw=d,
        )
        resources.append(res)

    # 若 query.resource.info 没返回任何资源，尝试用 name_map 构造
    if not resources and name_map:
        for rid, rname in name_map.items():
            resources.append(Resource(resource_id=rid, name=rname))

    # 拉取当前值（分批，避免单次请求过大）
    if resources:
        ids = [r.resource_id for r in resources]
        values: Dict[str, Any] = {}
        for i in range(0, len(ids), 50):
            batch = ids[i : i + 50]
            try:
                for item in await cloud.query_resource_values(device.did, batch):
                    if isinstance(item, dict):
                        values[str(item.get("resourceId"))] = item.get("value")
            except Exception as exc:
                _LOGGER.debug("query.resource.value failed for %s: %s", device.did, exc)
        for r in resources:
            if r.resource_id in values:
                r.value = values[r.resource_id]
            # 若未在定义里标明读写权限，按是否有值推断
            if not r.access:
                r.access = "readwrite"

    device.resources = {r.resource_id: r for r in resources}
    _LOGGER.debug(
        "Device %s (%s): %s resources", device.did, device.model, len(resources)
    )
    return resources


async def build_all_entities(
    devices: List[Device],
    cloud: AqaraCloud,
    include_patterns: Optional[List[str]] = None,
    exclude_patterns: Optional[List[str]] = None,
) -> Dict[str, List[EntitySpec]]:
    """为所有设备生成实体规格。默认不过滤任何资源。"""
    import re

    user_rules = load_user_profiles()
    info_cache: Dict[str, Any] = {}
    result: Dict[str, List[EntitySpec]] = {}

    # 批量查资源名（一次调用）
    names_by_device: Dict[str, Dict[str, str]] = {}
    try:
        raw_names = await cloud.query_resource_names([d.did for d in devices])
        parsed = _parse_names(raw_names)
        # 若返回带 subjectId，按其分组
        if isinstance(raw_names, list):
            for item in raw_names:
                if isinstance(item, dict) and item.get("subjectId"):
                    names_by_device[str(item["subjectId"])] = _parse_names(item)
        if parsed and not names_by_device:
            # 无法按设备分组时，所有设备共用
            for d in devices:
                names_by_device[d.did] = parsed
    except Exception as exc:
        _LOGGER.debug("query.resource.name failed: %s", exc)

    for dev in devices:
        names = names_by_device.get(dev.did)
        await enrich_resources(cloud, dev, names, info_cache)
        specs = build_entity_specs(dev.did, dev.name, list(dev.resources.values()), user_rules)

        # 用户配置的 include/exclude 过滤（仅当用户显式配置时才生效）
        if include_patterns:
            specs = [
                s for s in specs
                if any(re.search(p, s.resource_id, re.I) or re.search(p, s.name, re.I)
                       for p in include_patterns)
            ]
        if exclude_patterns:
            specs = [
                s for s in specs
                if not any(re.search(p, s.resource_id, re.I) or re.search(p, s.name, re.I)
                           for p in exclude_patterns)
            ]

        dev.entities = specs
        result[dev.did] = specs

    total = sum(len(v) for v in result.values())
    _LOGGER.info("Built %s entities for %s devices", total, len(devices))
    return result
