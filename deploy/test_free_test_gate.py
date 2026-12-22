import asyncio
import base64
import os
import sys
import types
import unittest
from unittest.mock import patch

def call_gate(headers=(), path="/", method="GET"):
    observed, messages = [], []
    fake = types.ModuleType("app.main")
    async def downstream(scope, receive, send):
        observed.append(scope)
        await send({"type":"http.response.start", "status":200, "headers":[]})
        await send({"type":"http.response.body", "body":b"ok"})
    fake.app = downstream
    app_pkg = types.ModuleType("app")
    app_pkg.__path__ = []
    with patch.dict(sys.modules, {"app": app_pkg, "app.main":fake}), patch.dict(os.environ, {
        "WEALTHLENS_TEST_ONLY":"1", "WEALTHLENS_TEST_GATE_PASSWORD":"test-only-long-gate-password",
    }):
        sys.modules.pop("free_test_gate",None)
        from free_test_gate import app
        async def receive(): return {"type":"http.request"}
        async def send(event): messages.append(event)
        asyncio.run(app({"type":"http","method":method,"path":path,"headers":list(headers)},receive,send))
    return messages[0]["status"], observed

def auth(value):
    return (b"authorization",b"Basic "+base64.b64encode(value.encode()))

class TestGate(unittest.TestCase):
    def test_no_credential_denied(self):
        self.assertEqual(call_gate()[0],401)
    def test_wrong_denied(self):
        self.assertEqual(call_gate([auth("preview:incorrect")])[0],401)
    def test_duplicate_denied(self):
        a=auth("preview:test-only-long-gate-password")
        self.assertEqual(call_gate([a,a])[0],401)
    def test_valid_passes_and_strips_header(self):
        status, observed=call_gate([auth("preview:test-only-long-gate-password"),(b"other",b"ok")])
        self.assertEqual(status,200)
        self.assertEqual(observed[0]["headers"],[(b"other",b"ok")])
    def test_health_only_get_bypass(self):
        self.assertEqual(call_gate(path="/api/health")[0],200)
        self.assertEqual(call_gate(path="/api/health",method="POST")[0],401)
        self.assertEqual(call_gate(path="/api/v1/ready")[0],401)
    def test_demo_denied(self):
        self.assertEqual(call_gate(path="/demo")[0],401)
