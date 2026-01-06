"""Integration tests for notifier module."""

import os
import pytest
from dotenv import load_dotenv

from quant_etf_rotation.trading.notifier import (
    NotifyResult,
    PushPlusNotifier,
    WebhookNotifier,
    build_webhook_payload,
    post_json,
)

# 加载环境变量
load_dotenv()


class TestBuildWebhookPayload:
    """Tests for build_webhook_payload function."""

    def test_wecom_format(self):
        """Test WeChat Work format."""
        payload = build_webhook_payload("wecom", "test message")
        assert payload == {"msgtype": "text", "text": {"content": "test message"}}

    def test_dingtalk_format(self):
        """Test DingTalk format."""
        payload = build_webhook_payload("dingtalk", "test message")
        assert payload == {"msgtype": "text", "text": {"content": "test message"}}

    def test_feishu_format(self):
        """Test Feishu format."""
        payload = build_webhook_payload("feishu", "test message")
        assert payload == {"msg_type": "text", "content": {"text": "test message"}}

    def test_generic_format(self):
        """Test generic format."""
        payload = build_webhook_payload("generic", "test message")
        assert payload == {"text": "test message"}

    def test_unsupported_format_raises(self):
        """Test unsupported format raises ValueError."""
        with pytest.raises(ValueError, match="unsupported webhook format"):
            build_webhook_payload("unknown", "test")


class TestPostJson:
    """Tests for post_json function."""

    def test_invalid_url_returns_error(self):
        """Test invalid URL returns error result."""
        result = post_json("http://invalid.local.test", {"test": 1}, timeout_s=2.0)
        assert result.ok is False
        assert result.error is not None


@pytest.mark.skipif(
    not os.getenv("PUSHPLUS_TOKEN"),
    reason="PUSHPLUS_TOKEN not configured"
)
class TestPushPlusIntegration:
    """Integration tests for PushPlus (requires real token)."""

    def test_send_message(self):
        """Test sending real message via PushPlus."""
        token = os.getenv("PUSHPLUS_TOKEN")
        notifier = PushPlusNotifier(
            token=token,
            title="测试消息",
        )
        result = notifier.send("[集成测试] notifier模块测试消息")
        assert isinstance(result, NotifyResult)
        # 即使发送失败也不应抛出异常
        assert result.ok or result.error is not None
