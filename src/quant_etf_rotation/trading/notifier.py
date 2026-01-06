#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
通知封装：WebHook / PushPlus / 企微应用消息。
"""

from __future__ import annotations

import json
import threading
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal, Optional

WebhookFormat = Literal["wecom", "dingtalk", "feishu", "generic"]
NotifyFormat = Literal["wecom", "wecom_app", "dingtalk", "feishu", "generic", "pushplus"]


# Token 缓存
_TOKEN_CACHE: dict[str, str] = {}  # key -> token
_TOKEN_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True)
class NotifyResult:
    ok: bool
    status: Optional[int]
    error: Optional[str]


def build_webhook_payload(fmt: WebhookFormat, content: str) -> dict[str, Any]:
    text = str(content)
    if fmt == "wecom":
        return {"msgtype": "text", "text": {"content": text}}
    if fmt == "dingtalk":
        return {"msgtype": "text", "text": {"content": text}}
    if fmt == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if fmt == "generic":
        return {"text": text}
    raise ValueError(f"unsupported webhook format: {fmt!r}")


def post_json(url: str, payload: dict[str, Any], *, timeout_s: float = 10.0) -> NotifyResult:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url=str(url),
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            return NotifyResult(ok=200 <= status < 300, status=status, error=None)
    except Exception as exc:
        return NotifyResult(ok=False, status=None, error=str(exc))


@dataclass(frozen=True)
class WebhookNotifier:
    url: str
    fmt: WebhookFormat = "wecom"
    timeout_s: float = 10.0
    strict: bool = False

    def send(self, content: str) -> NotifyResult:
        payload = build_webhook_payload(self.fmt, content)
        res = post_json(self.url, payload, timeout_s=self.timeout_s)
        if self.strict and not res.ok:
            raise RuntimeError(f"notify failed: {res}")
        return res


def _http_get_json(url: str, *, timeout_s: float) -> dict[str, Any]:
    req = urllib.request.Request(str(url), method="GET")
    with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
        body = resp.read()
    return json.loads(body.decode("utf-8"))


def _http_post_json_read_json(url: str, payload: dict[str, Any], *, timeout_s: float) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url=str(url),
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
        resp_body = resp.read()
    return json.loads(resp_body.decode("utf-8"))


@dataclass(frozen=True)
class WeComAppNotifier:
    """
    企业微信"自建应用"推送（点对点，不需要群机器人）。

    需要：
    - corp_id
    - corp_secret（应用 Secret）
    - agent_id
    - to_user（接收人 userid）

    Token 会自动缓存，进程生命周期内复用。
    """

    corp_id: str
    corp_secret: str
    agent_id: int
    to_user: str
    timeout_s: float = 10.0
    strict: bool = False

    def _get_cache_key(self) -> str:
        return f"{self.corp_id}:{self.agent_id}"

    def _get_token(self) -> str:
        cache_key = self._get_cache_key()

        # 检查缓存
        with _TOKEN_CACHE_LOCK:
            if cache_key in _TOKEN_CACHE:
                return _TOKEN_CACHE[cache_key]

        # 获取新 token
        url = f"https://qyapi.weixin.qq.com/cgi-bin/gettoken?corpid={self.corp_id}&corpsecret={self.corp_secret}"
        data = _http_get_json(url, timeout_s=self.timeout_s)
        if int(data.get("errcode", -1) or -1) != 0:
            raise RuntimeError(f"wecom gettoken failed: {data}")
        token = str(data.get("access_token", "") or "")
        if not token:
            raise RuntimeError(f"wecom gettoken empty token: {data}")

        # 缓存 token
        with _TOKEN_CACHE_LOCK:
            _TOKEN_CACHE[cache_key] = token

        return token

    def send(self, content: str) -> NotifyResult:
        try:
            token = self._get_token()
            url = f"https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token={token}"
            payload = {
                "touser": str(self.to_user),
                "msgtype": "text",
                "agentid": int(self.agent_id),
                "text": {"content": str(content)},
                "safe": 0,
            }
            data = _http_post_json_read_json(url, payload, timeout_s=self.timeout_s)
            ok = int(data.get("errcode", -1) or -1) == 0
            res = NotifyResult(ok=ok, status=200, error=None if ok else json.dumps(data, ensure_ascii=False))
            if self.strict and not res.ok:
                raise RuntimeError(f"notify failed: {data}")
            return res
        except Exception as exc:
            if self.strict:
                raise
            return NotifyResult(ok=False, status=None, error=str(exc))


@dataclass(frozen=True)
class PushPlusNotifier:
    """
    PushPlus 微信公众号推送。

    注册：https://www.pushplus.plus/
    微信扫码关注公众号，获取 token 即可使用。
    免费版每天 200 条。

    channel: wechat(微信公众号), mail(邮箱), cp(企业微信), webhook
    """

    token: str
    title: str = "ETF轮动信号"
    template: str = "html"
    channel: str = "wechat"  # wechat, mail, cp, webhook
    to: str = ""  # 邮箱地址或好友token
    timeout_s: float = 10.0
    strict: bool = False

    def send(self, content: str) -> NotifyResult:
        url = "https://www.pushplus.plus/send"
        payload = {
            "token": self.token,
            "title": self.title,
            "content": str(content),
            "template": self.template,
            "channel": self.channel,
        }
        if self.to:
            payload["to"] = self.to
        try:
            data = _http_post_json_read_json(url, payload, timeout_s=self.timeout_s)
            ok = int(data.get("code", -1) or -1) == 200
            res = NotifyResult(ok=ok, status=200, error=None if ok else data.get("msg", "unknown"))
            if self.strict and not res.ok:
                raise RuntimeError(f"pushplus notify failed: {data}")
            return res
        except Exception as exc:
            if self.strict:
                raise
            return NotifyResult(ok=False, status=None, error=str(exc))
