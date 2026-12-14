"""内置 Web UI：用 Aqara 账号 + 短信/邮箱验证码完成官方授权登录。"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Dict, Optional

from aiohttp import web

from aqara_api import AqaraCloud, AqaraCloudError

_LOGGER = logging.getLogger("aqara.web")


def format_api_error(exc: AqaraCloudError) -> str:
    """把 Aqara 错误码转成可操作的中文提示。"""
    if exc.code == 106:
        return (
            "106: 签名无效或开发者项目的数据服务已被停止。请先查看 Aqara 开发者账号邮箱："
            "若收到“API 调用/消息推送超过每月 10 万次免费额度、已停止项目数据服务”的通知，"
            "需联系 Aqara 商务恢复服务或升级配额；否则请确认 AppId/AppKey/KeyId 来自同一个"
            "已审核通过的应用，并可尝试把 KeyId 开头的 K. 去掉后重启插件。"
        )
    if exc.code in (108, 109):
        return f"{exc.code}: 登录状态已失效，请重新登录。"
    if exc.code == 302:
        return "302: 参数错误。请检查账号格式、账号类型和 accessTokenValidity 设置。"
    if exc.code == 817:
        return "817: 验证码发送过于频繁，请稍后再试。"
    return f"{exc.code}: {exc.message}"


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Aqara Cloud Bridge</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         margin: 0; padding: 24px; background: #f6f7f9; color: #222; }
  .card { max-width: 620px; margin: 0 auto; background: #fff; border-radius: 14px;
          padding: 28px 32px; box-shadow: 0 4px 20px rgba(0,0,0,.07); }
  h1 { margin: 0 0 6px; font-size: 22px; }
  .sub { color: #667; font-size: 13px; margin-bottom: 22px; }
  label { display: block; font-size: 13px; font-weight: 600; margin: 14px 0 6px; }
  input, select { width: 100%; box-sizing: border-box; padding: 10px 12px;
                  border: 1px solid #d5d9df; border-radius: 8px; font-size: 14px; }
  button { margin-top: 16px; padding: 10px 18px; border: 0; border-radius: 8px;
           background: #1668dc; color: #fff; font-size: 14px; cursor: pointer; }
  button.secondary { background: #eef1f5; color: #333; }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .row { display: flex; gap: 10px; align-items: flex-end; }
  .row > div { flex: 1; }
  .msg { margin-top: 16px; padding: 10px 12px; border-radius: 8px; font-size: 13px; display: none; }
  .msg.ok { display: block; background: #e8f7ee; color: #14622f; }
  .msg.err { display: block; background: #fdecec; color: #a02121; }
  .status { border-left: 4px solid #1668dc; background: #f0f6ff; padding: 12px 16px;
            border-radius: 6px; font-size: 14px; margin: 18px 0; }
  code { font-size: 12px; background: #f2f4f7; padding: 2px 5px; border-radius: 4px; }
  .hint { font-size: 12px; color: #778; margin-top: 8px; line-height: 1.6; }
</style>
</head>
<body>
<div class="card">
  <h1>Aqara Cloud Bridge</h1>
  <div class="sub">通过 Aqara 官方云 API 接入 Home Assistant · 账号授权登录</div>

  <div id="statusBox" class="status">正在检查登录状态…</div>
  <div id="msg" class="msg"></div>

  <div id="loginForm" style="display:none">
    <label>账号类型</label>
    <select id="accountType">
      <option value="0">手机号 / 邮箱（Aqara 账号）</option>
      <option value="1">其他账号类型</option>
    </select>
    <label>Aqara 账号（手机号或邮箱）</label>
    <input id="account" placeholder="例如 13800138000 或 name@example.com">
    <div class="row">
      <div>
        <label>短信 / 邮箱验证码</label>
        <input id="code" placeholder="6 位验证码">
      </div>
      <button id="sendBtn" class="secondary" type="button">发送验证码</button>
    </div>
    <button id="loginBtn" type="button">登录并同步设备</button>
    <div class="hint">验证码由 Aqara 官方发送到你的手机/邮箱。凭据仅在本容器内保存于 <code>/data/token.json</code>。</div>
  </div>

  <div id="loggedBox" style="display:none">
    <button id="syncBtn" type="button">立即重新同步设备</button>
    <button id="logoutBtn" class="secondary" type="button">退出登录</button>
  </div>
</div>

<script>
const $ = id => document.getElementById(id);
function showMsg(text, ok) {
  const m = $('msg'); m.textContent = text; m.className = 'msg ' + (ok ? 'ok' : 'err');
}
async function api(path, body) {
  const r = await fetch(path, {method: body ? 'POST' : 'GET',
    headers: body ? {'Content-Type':'application/json'} : {},
    body: body ? JSON.stringify(body) : undefined});
  return await r.json();
}
async function refresh() {
  const s = await api('api/status');
  if (s.logged_in) {
    $('statusBox').innerHTML = `✅ 已登录 · openId: <code>${s.open_id || '-'}</code><br>设备: ${s.device_count} · 实体: ${s.entity_count}`;
    $('loginForm').style.display = 'none';
    $('loggedBox').style.display = 'block';
  } else if (s.credentials_ready === false) {
    $('statusBox').innerHTML = '⚠️ 尚未配置开发者凭据。请先到加载项「配置」页填写 <b>AppId / AppKey / KeyId</b>（Aqara 开放平台应用的凭据），保存并重启本加载项后，再回来登录。';
    $('loginForm').style.display = 'none';
    $('loggedBox').style.display = 'none';
  } else {
    $('statusBox').textContent = '尚未登录，请使用 Aqara 账号授权。';
    $('loginForm').style.display = 'block';
    $('loggedBox').style.display = 'none';
  }
}
$('sendBtn').onclick = async () => {
  const account = $('account').value.trim();
  if (!account) return showMsg('请输入 Aqara 账号', false);
  $('sendBtn').disabled = true;
  try {
    const r = await api('api/send-code', {account, account_type: Number($('accountType').value)});
    showMsg(r.ok ? '验证码已发送，请查收短信/邮件。' : ('发送失败：' + r.error), r.ok);
  } catch (e) { showMsg('请求失败：' + e, false); }
  $('sendBtn').disabled = false;
};
$('loginBtn').onclick = async () => {
  const body = {account: $('account').value.trim(),
    code: $('code').value.trim(), account_type: Number($('accountType').value)};
  if (!body.account || !body.code) return showMsg('请填写账号和验证码', false);
  $('loginBtn').disabled = true;
  try {
    const r = await api('api/login', body);
    if (r.ok) { showMsg('登录成功，正在同步设备…', true); await refresh(); }
    else showMsg('登录失败：' + r.error, false);
  } catch (e) { showMsg('请求失败：' + e, false); }
  $('loginBtn').disabled = false;
};
$('syncBtn').onclick = async () => {
  const r = await api('api/resync', {});
  showMsg(r.ok ? ('同步完成：' + r.devices + ' 台设备 / ' + r.entities + ' 个实体') : ('同步失败：' + r.error), r.ok);
  await refresh();
};
$('logoutBtn').onclick = async () => {
  await api('api/logout', {}); showMsg('已退出登录', true); await refresh();
};
refresh();
</script>
</body>
</html>
"""


class AuthServer:
    def __init__(
        self,
        cloud: AqaraCloud,
        port: int = 8099,
        stats_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        on_login: Optional[Callable[[], Awaitable[None]]] = None,
        on_logout: Optional[Callable[[], None]] = None,
        on_resync: Optional[Callable[[], Awaitable[None]]] = None,
    ):
        self.cloud = cloud
        self.port = port
        self.stats_provider = stats_provider
        self.on_login = on_login
        self.on_logout = on_logout
        self.on_resync = on_resync
        self.runner: Optional[web.AppRunner] = None

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/", self.index)
        app.router.add_get("/api/status", self.status)
        app.router.add_post("/api/send-code", self.send_code)
        app.router.add_post("/api/login", self.login)
        app.router.add_post("/api/logout", self.logout)
        app.router.add_post("/api/resync", self.resync)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "0.0.0.0", self.port)
        await site.start()
        _LOGGER.info("Web UI listening on port %s", self.port)

    async def stop(self) -> None:
        if self.runner:
            await self.runner.cleanup()

    async def index(self, request: web.Request) -> web.Response:
        return web.Response(text=HTML, content_type="text/html", charset="utf-8")

    async def status(self, request: web.Request) -> web.Response:
        stats = self.stats_provider() if self.stats_provider else {}
        return web.json_response({
            "logged_in": self.cloud.is_logged_in,
            "credentials_ready": bool(
                self.cloud.app_id and self.cloud.app_key and self.cloud.key_id
            ),
            "open_id": self.cloud.open_id,
            "expires_at": self.cloud.expires_at,
            "device_count": stats.get("devices", 0),
            "entity_count": stats.get("entities", 0),
        })

    async def send_code(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            account = str(body.get("account", "")).strip()
            account_type = int(body.get("account_type", 0))
            if not account:
                return web.json_response({"ok": False, "error": "账号不能为空"})
            await self.cloud.send_auth_code(account, account_type)
            return web.json_response({"ok": True})
        except AqaraCloudError as exc:
            return web.json_response({"ok": False, "error": format_api_error(exc)})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)})

    async def login(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            account = str(body.get("account", "")).strip()
            code = str(body.get("code", "")).strip()
            account_type = int(body.get("account_type", 0))
            if not account or not code:
                return web.json_response({"ok": False, "error": "账号或验证码为空"})
            await self.cloud.exchange_token(code, account, account_type)
            if self.on_login:
                await self.on_login()
            return web.json_response({"ok": True})
        except AqaraCloudError as exc:
            return web.json_response({"ok": False, "error": format_api_error(exc)})
        except Exception as exc:
            _LOGGER.exception("login failed")
            return web.json_response({"ok": False, "error": str(exc)})

    async def logout(self, request: web.Request) -> web.Response:
        self.cloud.clear_token()
        if self.on_logout:
            self.on_logout()
        return web.json_response({"ok": True})

    async def resync(self, request: web.Request) -> web.Response:
        if not self.cloud.is_logged_in:
            return web.json_response({"ok": False, "error": "尚未登录"})
        try:
            if self.on_resync:
                await self.on_resync()
            stats = self.stats_provider() if self.stats_provider else {}
            return web.json_response({
                "ok": True,
                "devices": stats.get("devices", 0),
                "entities": stats.get("entities", 0),
            })
        except Exception as exc:
            _LOGGER.exception("resync failed")
            return web.json_response({"ok": False, "error": str(exc)})
