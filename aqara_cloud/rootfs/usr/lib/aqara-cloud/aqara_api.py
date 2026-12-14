"""Aqara 官方云 API 封装。

参考 Aqara 开放平台文档：
  https://opendoc.aqara.cn/docs/云开发/授权管理/Aqara账号授权模式.html
  https://opendoc.aqara.cn/docs/云对接开发手册/API使用指南/Sign生成规则.html

签名规则（与官方 SDK 一致）：
  sign = MD5( ("AccessToken={token}&Appid={appid}&Keyid={keyid}&Nonce={nonce}&Time={time}" + appkey).lower() )
  无 token 时省略 AccessToken 段。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import string
import time
from typing import Any, Dict, List, Optional

import aiohttp

_LOGGER = logging.getLogger("aqara.api")

# 各区域 API 网关（Aqara 开放平台）
API_DOMAIN = {
    "CN": "open-cn.aqara.com",
    "USA": "open-usa.aqara.com",
    "KR": "open-kr.aqara.com",
    "RU": "open-ru.aqara.com",
    "GER": "open-ger.aqara.com",
}


def gen_random_string(length: int = 16) -> str:
    seq = string.ascii_uppercase + string.digits
    return "".join(random.choice(seq) for _ in range(length))


def gen_sign(
    access_token: str,
    app_id: str,
    key_id: str,
    nonce: str,
    timestamp: str,
    app_key: str,
) -> str:
    s = f"Appid={app_id}&Keyid={key_id}&Nonce={nonce}&Time={timestamp}{app_key}"
    if access_token:
        s = f"AccessToken={access_token}&{s}"
    return hashlib.md5(s.lower().encode("utf-8")).hexdigest()


class AqaraCloudError(Exception):
    """Aqara 云 API 调用异常。"""

    def __init__(self, code: int, message: str, request_id: str = ""):
        self.code = code
        self.message = message
        self.request_id = request_id
        super().__init__(f"Aqara API error {code}: {message}")


class AqaraCloud:
    """Aqara 云 API 异步客户端。"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        app_id: str,
        app_key: str,
        key_id: str,
        region: str = "CN",
        token_file: str = "/data/token.json",
    ):
        self.session = session
        self.app_id = app_id
        self.app_key = app_key
        self.key_id = key_id
        self.region = region if region in API_DOMAIN else "CN"
        self.api_url = f"https://{API_DOMAIN[self.region]}/v3.0/open/api"
        self.token_file = token_file

        self.access_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.open_id: Optional[str] = None
        self.expires_at: float = 0.0
        self._token_lock = asyncio.Lock()
        self._on_token_change = None

        self.load_token()

    # ---------- token 持久化 ----------

    def set_token_callback(self, callback) -> None:
        self._on_token_change = callback

    def load_token(self) -> bool:
        try:
            if not os.path.exists(self.token_file):
                return False
            with open(self.token_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.access_token = data.get("accessToken")
            self.refresh_token = data.get("refreshToken")
            self.open_id = data.get("openId")
            self.expires_at = float(data.get("expiresAt", 0))
            _LOGGER.info("Loaded saved token (openId=%s)", self.open_id)
            return bool(self.access_token)
        except Exception as exc:
            _LOGGER.warning("Failed to load token: %s", exc)
            return False

    def save_token(self, result: Dict[str, Any]) -> None:
        expires_in = int(result.get("expiresIn", result.get("expires_in", 86400)))
        self.access_token = result.get("accessToken", result.get("access_token"))
        self.refresh_token = result.get("refreshToken", result.get("refresh_token"))
        self.open_id = result.get("openId")
        self.expires_at = time.time() + expires_in
        try:
            os.makedirs(os.path.dirname(self.token_file), exist_ok=True)
            tmp = self.token_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "accessToken": self.access_token,
                        "refreshToken": self.refresh_token,
                        "openId": self.open_id,
                        "expiresAt": self.expires_at,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            os.replace(tmp, self.token_file)
            os.chmod(self.token_file, 0o600)
            _LOGGER.info("Token saved, expires in %s seconds", expires_in)
        except Exception as exc:
            _LOGGER.error("Failed to save token: %s", exc)
        if self._on_token_change:
            try:
                self._on_token_change()
            except Exception:
                _LOGGER.exception("token change callback failed")

    def clear_token(self) -> None:
        self.access_token = None
        self.refresh_token = None
        self.open_id = None
        self.expires_at = 0.0
        try:
            if os.path.exists(self.token_file):
                os.remove(self.token_file)
        except Exception as exc:
            _LOGGER.warning("Failed to remove token file: %s", exc)

    @property
    def is_logged_in(self) -> bool:
        return bool(self.access_token)

    # ---------- 底层请求 ----------

    def _headers(self) -> Dict[str, str]:
        nonce = gen_random_string(16)
        timestamp = str(int(time.time() * 1000))
        sign = gen_sign(
            self.access_token or "",
            self.app_id,
            self.key_id,
            nonce,
            timestamp,
            self.app_key,
        )
        headers = {
            "Content-Type": "application/json",
            "Appid": self.app_id,
            "Keyid": self.key_id,
            "Nonce": nonce,
            "Time": timestamp,
            "Sign": sign,
            "Lang": "zh",
        }
        if self.access_token:
            headers["Accesstoken"] = self.access_token
        return headers

    async def request(
        self,
        intent: str,
        data: Optional[Dict[str, Any]] = None,
        list_data: bool = False,
        _retry: int = 1,
    ) -> Dict[str, Any]:
        """调用 Aqara 云 API，返回完整 JSON。失败抛 AqaraCloudError。"""
        data = {k: v for k, v in (data or {}).items() if v is not None}
        payload = {
            "intent": intent,
            "data": [data] if list_data else data,
        }
        try:
            async with self.session.post(
                self.api_url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                raw = await resp.read()
            jo = json.loads(raw)
        except Exception as exc:
            _LOGGER.error("Request %s failed: %s", intent, exc)
            raise AqaraCloudError(-1, str(exc)) from exc

        code = jo.get("code", -1)
        if code == 0:
            return jo

        _LOGGER.warning("API %s returned code=%s msg=%s", intent, code, jo.get("message"))

        # 108: token 过期/异常，自动刷新后重试一次
        if code in (108, 109) and _retry > 0 and self.refresh_token:
            async with self._token_lock:
                refreshed = await self._do_refresh_token(self.refresh_token)
            if refreshed:
                return await self.request(intent, data, list_data, _retry - 1)

        raise AqaraCloudError(code, str(jo.get("message", "")), str(jo.get("requestId", "")))

    async def result(
        self,
        intent: str,
        data: Optional[Dict[str, Any]] = None,
        list_data: bool = False,
    ) -> Any:
        jo = await self.request(intent, data, list_data)
        return jo.get("result")

    # ---------- 授权 ----------

    async def send_auth_code(
        self,
        account: str,
        account_type: int = 0,
        validity: str = "10y",
    ) -> Dict[str, Any]:
        """向 Aqara 账号发送短信/邮箱验证码。"""
        return await self.request(
            "config.auth.getAuthCode",
            {
                "account": account,
                "accountType": account_type,
                "accessTokenValidity": validity,
            },
        )

    async def exchange_token(
        self,
        auth_code: str,
        account: str,
        account_type: int = 0,
    ) -> Dict[str, Any]:
        """用验证码换取 accessToken / refreshToken。"""
        jo = await self.request(
            "config.auth.getToken",
            {
                "authCode": auth_code,
                "account": account,
                "accountType": account_type,
            },
        )
        self.save_token(jo.get("result", {}))
        return jo

    async def _do_refresh_token(self, refresh_token: str) -> bool:
        try:
            jo = await self.request(
                "config.auth.refreshToken",
                {"refreshToken": refresh_token},
                _retry=0,
            )
            self.save_token(jo.get("result", {}))
            return True
        except Exception as exc:
            _LOGGER.error("Refresh token failed: %s", exc)
            return False

    async def refresh_token_now(self) -> bool:
        if not self.refresh_token:
            return False
        async with self._token_lock:
            return await self._do_refresh_token(self.refresh_token)

    # ---------- 设备 ----------

    async def query_devices(self, page_size: int = 100) -> List[Dict[str, Any]]:
        """分页查询账号下所有设备（含网关和子设备）。"""
        devices: List[Dict[str, Any]] = []
        page = 1
        while True:
            result = await self.result(
                "query.device.info",
                {"pageNum": page, "pageSize": page_size},
            )
            batch = (result or {}).get("data", []) or []
            devices.extend(batch)
            _LOGGER.debug("query.device.info page=%s got=%s", page, len(batch))
            if len(batch) < page_size:
                break
            page += 1
            if page > 200:
                break
        return devices

    async def query_sub_devices(self, did: str) -> List[Dict[str, Any]]:
        result = await self.result("query.device.subInfo", {"did": did})
        return (result or {}).get("data", []) or []

    async def query_positions(self, position_ids: List[str]) -> Dict[str, str]:
        if not position_ids:
            return {}
        try:
            result = await self.result(
                "query.position.detail", {"positionIds": position_ids}
            )
            out = {}
            for item in result or []:
                if isinstance(item, dict):
                    out[item.get("positionId")] = item.get("positionName", "")
            return out
        except Exception as exc:
            _LOGGER.warning("query.position.detail failed: %s", exc)
            return {}

    # ---------- 资源（属性） ----------

    async def query_resource_info(
        self, model: str, resource_id: Optional[str] = None
    ) -> Any:
        """查询某型号开放的所有资源定义。返回结构尽量原样交给上层解析。"""
        return await self.result(
            "query.resource.info",
            {"model": model, "resourceId": resource_id},
        )

    async def query_resource_names(self, subject_ids: List[str]) -> List[Any]:
        try:
            result = await self.result(
                "query.resource.name", {"subjectIds": subject_ids}
            )
            return result or []
        except Exception as exc:
            _LOGGER.debug("query.resource.name failed: %s", exc)
            return []

    async def query_resource_values(
        self, did: str, resource_ids: List[str]
    ) -> List[Dict[str, Any]]:
        if not resource_ids:
            return []
        result = await self.result(
            "query.resource.value",
            {"resources": [{"subjectId": did, "resourceIds": resource_ids}]},
        )
        return result or []

    async def write_resource(self, did: str, resource_id: str, value: Any) -> Any:
        """写设备资源（控制设备）。"""
        value_str = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        return await self.request(
            "write.resource.device",
            {
                "subjectId": did,
                "resources": [{"resourceId": resource_id, "value": value_str}],
            },
            list_data=True,
        )

    async def subscribe(self, did: str, resource_ids: List[str], attach: str = "") -> Any:
        return await self.result(
            "config.resource.subscribe",
            {
                "resources": [
                    {
                        "subjectId": did,
                        "resourceIds": resource_ids,
                        "attach": attach,
                    }
                ]
            },
        )

    async def fetch_history(
        self, did: str, resource_ids: List[str], size: int = 10
    ) -> List[Dict[str, Any]]:
        end = int(time.time() * 1000)
        start = end - 7 * 24 * 3600 * 1000
        result = await self.result(
            "fetch.resource.history",
            {
                "subjectId": did,
                "resourceIds": resource_ids,
                "startTime": start,
                "endTime": end,
                "size": size,
            },
        )
        return result or []
