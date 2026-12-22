import asyncio
import base64
import os
import sys
import types
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

ORIGIN = "https://wealthlens-example.onrender.com"
GATE = "test-only-long-gate-password"
ACCESS = "/__preview_access"


def call_gate(headers=(), path="/", method="GET", body=b"", now=None, stall=False):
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
        "WEALTHLENS_TEST_ONLY":"1", "WEALTHLENS_TEST_GATE_PASSWORD":GATE,
        "WEALTHLENS_HOSTED_ORIGIN":ORIGIN,
    }):
        sys.modules.pop("free_test_gate",None)
        from free_test_gate import app
        events = iter([{"type":"http.request","body":body,"more_body":False}])
        async def receive():
            if stall: await asyncio.Event().wait()
            return next(events)
        async def send(event): messages.append(event)
        with patch("free_test_gate.time.time", return_value=now if now is not None else 10000), patch("free_test_gate.FORM_READ_SECONDS", 0.01):
            asyncio.run(app({"type":"http","method":method,"path":path,"headers":list(headers)},receive,send))
    return messages[0]["status"], observed, dict(messages[0]["headers"]), messages[1]["body"]


def auth(value):
    return (b"authorization",b"Basic "+base64.b64encode(value.encode()))


def password_headers(origin=ORIGIN):
    return [(b"origin",origin.encode()),(b"content-type",b"application/x-www-form-urlencoded")]


def submit(password=GATE, origin=ORIGIN, now=10000):
    return call_gate(password_headers(origin), ACCESS, "POST", urlencode({"password":password}).encode(), now)


def cookie_header(now=10000):
    result=submit(now=now)
    assert result[0]==303
    return (b"cookie",result[2][b"set-cookie"].split(b";",1)[0])


class TestGate(unittest.TestCase):
    def test_no_credential_denied(self):
        self.assertEqual(call_gate()[0],401)
    def test_wrong_denied(self):
        self.assertEqual(call_gate([auth("preview:incorrect")])[0],401)
    def test_duplicate_denied(self):
        a=auth("preview:"+GATE)
        self.assertEqual(call_gate([a,a])[0],401)
    def test_valid_passes_and_strips_header(self):
        status, observed, _, _=call_gate([auth("preview:"+GATE),(b"other",b"ok")])
        self.assertEqual(status,200)
        self.assertEqual(observed[0]["headers"],[(b"other",b"ok")])
        self.assertEqual(call_gate([auth("preview:"+GATE)])[2][b"x-robots-tag"], b"noindex, nofollow, noarchive")
    def test_health_only_get_bypass(self):
        self.assertEqual(call_gate(path="/api/health")[0],200)
        self.assertEqual(call_gate(path="/api/health",method="POST")[0],401)
        self.assertEqual(call_gate(path="/api/v1/ready")[0],401)
    def test_demo_denied(self):
        self.assertEqual(call_gate(path="/demo")[0],401)
    def test_html_navigation_only_redirects_to_public_gate_form(self):
        status, observed, hdr, body=call_gate([(b"accept",b"text/html")])
        self.assertEqual((status,observed,hdr[b"location"]),(303,[],ACCESS.encode()))
        status, observed, hdr, body=call_gate(path=ACCESS)
        self.assertEqual((status,observed),(200,[]))
        self.assertIn(b'type="password"',body)
        self.assertNotIn(GATE.encode(),body)
        self.assertIn(b"WL-ORIGIN-TOP050111-20261222-7F3B9C", body)
        self.assertIn(b"AGPL-3.0", body)
        self.assertIn(b"no-store",hdr[b"cache-control"])
        self.assertEqual(hdr[b"strict-transport-security"], b"max-age=31536000")
        self.assertIn(b"noindex", hdr[b"x-robots-tag"])
        self.assertIn(b"frame-ancestors", hdr[b"content-security-policy"])
        self.assertIn(b"payment=()", hdr[b"permissions-policy"])
    def test_wrong_password_and_cross_origin_do_not_issue_cookie(self):
        self.assertEqual(submit("wrong")[0],401)
        self.assertNotIn(b"set-cookie",submit("wrong")[2])
        self.assertEqual(submit(origin="https://evil.example.com")[0],403)
        self.assertNotIn(b"set-cookie",submit(origin="https://evil.example.com")[2])
    def test_success_cookie_is_secure_expiring_and_stripped_from_app(self):
        status, _, hdr, _=submit()
        self.assertEqual(status,303)
        cookie=hdr[b"set-cookie"]
        for value in (b"__Host-",b"Path=/",b"Secure",b"HttpOnly",b"SameSite=Strict",b"Max-Age=28800"):
            self.assertIn(value,cookie)
        self.assertNotIn(GATE.encode(),cookie)
        signed=cookie.split(b";",1)[0]
        status, observed, _, _=call_gate([(b"cookie",signed+b"; __Host-wealthlens_session=synthetic")],"/api/v1/workspace")
        self.assertEqual(status,200)
        self.assertEqual(observed[0]["headers"],[(b"cookie",b"__Host-wealthlens_session=synthetic")])
    def test_expired_tampered_and_duplicate_cookies_denied(self):
        h=cookie_header()
        self.assertEqual(call_gate([h],now=10000+28800)[0],401)
        altered=h[1][:-1]+(b"0" if h[1][-1:]!=b"0" else b"1")
        self.assertEqual(call_gate([(b"cookie",altered)])[0],401)
        self.assertEqual(call_gate([h,h])[0],401)
    def test_cached_basic_browser_navigation_upgrades_to_signed_cookie(self):
        basic=auth("preview:"+GATE)
        status, _, hdr, _=call_gate([basic,(b"accept",b"text/html")])
        self.assertEqual((status,hdr[b"location"]),(303,ACCESS.encode()))
        status, _, hdr, _=call_gate([basic],ACCESS)
        self.assertEqual(status,303)
        signed=hdr[b"set-cookie"].split(b";",1)[0]
        self.assertEqual(call_gate([(b"cookie",signed)],"/api/v1/auth/session")[0],200)
    def test_ajax_auth_expiry_does_not_open_native_basic_popup(self):
        status, _, hdr, body=call_gate([(b"x-wealthlens",b"hosted")],"/api/v1/auth/login","POST",b"{}")
        self.assertEqual(status,403)
        self.assertNotIn(b"www-authenticate",hdr)
        self.assertIn(b"application/json",hdr[b"content-type"])
    def test_form_bounds_and_wrong_method(self):
        self.assertEqual(call_gate(password_headers(),ACCESS,"POST",b"x"*1025)[0],413)
        self.assertEqual(call_gate(path=ACCESS,method="PUT")[0],405)
        self.assertEqual(call_gate([(b"origin",ORIGIN.encode())],ACCESS,"POST",b"password=x")[0],415)
    def test_slow_gate_request_times_out_without_issuing_cookie(self):
        status, observed, hdr, _ = call_gate(password_headers(), ACCESS, "POST", stall=True)
        self.assertEqual((status, observed), (408, []))
        self.assertNotIn(b"set-cookie", hdr)
    def test_declared_length_and_oversized_basic_headers_are_bounded(self):
        headers = password_headers()
        for length, status in [(b"1025",413),(b"not-a-number",400),(b"999999999999999999999999",400)]:
            self.assertEqual(call_gate([*headers, (b"content-length",length)], ACCESS,"POST", stall=True)[0],status)
        self.assertEqual(call_gate([*headers,(b"content-length",b"1"),(b"content-length",b"1")], ACCESS,"POST", stall=True)[0],400)
        self.assertEqual(call_gate([*headers,(b"content-length",b"1")],ACCESS,"POST",b"password=x")[0],400)
        self.assertEqual(call_gate([(b"authorization",b"Basic "+b"A"*5000)])[0],401)
    def test_correct_cookie_does_not_bypass_app(self):
        # Perimeter forwards request; application auth still decides data access.
        status, observed, _, _=call_gate([cookie_header()],"/api/v1/workspace")
        self.assertEqual((status,len(observed)),(200,1))
        self.assertEqual(observed[0]["headers"],[])

if __name__ == "__main__":
    unittest.main()
