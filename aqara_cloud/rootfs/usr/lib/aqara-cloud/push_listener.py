"""Aqara RocketMQ 消息推送订阅（实时属性变化与事件）。"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any, Awaitable, Callable, Optional

_LOGGER = logging.getLogger("aqara.push")

# Aqara 官方消息推送 Nameserver（中国区）
NAMESRV = "3rd-subscription.aqara.cn:9876"


class PushListener:
    """把 Aqara RocketMQ 推送转成异步回调。"""

    def __init__(
        self,
        app_id: str,
        app_key: str,
        key_id: str,
        loop: asyncio.AbstractEventLoop,
        callback: Callable[[Dict[str, Any]], Awaitable[None]],
    ):
        self.app_id = app_id
        self.app_key = app_key
        self.key_id = key_id
        self.loop = loop
        self.callback = callback
        self._consumer = None
        self._started = False

    def start(self) -> bool:
        """启动订阅。返回是否成功（依赖 rocketmq SDK 与 librocketmq.so）。"""
        try:
            from rocketmq.client import PushConsumer
        except Exception as exc:
            _LOGGER.warning(
                "RocketMQ SDK unavailable (%s). Falling back to polling only.", exc
            )
            return False

        try:
            consumer = PushConsumer(self.app_id)
            consumer.set_namesrv_addr(NAMESRV)
            consumer.set_session_credentials(self.key_id, self.app_key, "")
            consumer.subscribe(self.app_id, self._on_message)

            def run() -> None:
                try:
                    consumer.start()
                    _LOGGER.info("RocketMQ consumer started (topic=%s)", self.app_id)
                except Exception as exc:
                    _LOGGER.error("RocketMQ consumer failed: %s", exc)

            thread = threading.Thread(target=run, name="aqara-rocketmq", daemon=True)
            thread.start()
            self._consumer = consumer
            self._started = True
            return True
        except Exception as exc:
            _LOGGER.error("Failed to start RocketMQ listener: %s", exc)
            return False

    def _on_message(self, msg) -> None:
        try:
            body = msg.body
            if isinstance(body, bytes):
                body = body.decode("utf-8", "replace")
            data = json.loads(body)
            asyncio.run_coroutine_threadsafe(self.callback(data), self.loop)
        except Exception as exc:
            _LOGGER.warning("Failed to parse push message: %s", exc)

    def stop(self) -> None:
        if self._consumer and self._started:
            try:
                self._consumer.shutdown()
            except Exception:
                pass
        self._started = False
