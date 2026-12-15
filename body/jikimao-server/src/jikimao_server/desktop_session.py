"""Require the locally launched desktop for privileged API and conversation traffic."""
import hashlib
import hmac


class DesktopSession:
    def __init__(self, app, *, secret, portable=False):
        self.app = app
        self.secret = secret.encode("ascii")
        self.portable = portable
        self.ready = hashlib.sha256(self.secret).hexdigest().encode("ascii")

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if (self.portable and self.secret and kind == "http"
                and scope["path"] == "/local-startup" and scope["method"] == "GET"):
            # Handle this before the static frontend mount. The random per-launch
            # secret stays in memory and is never included in this response.
            await send({"type": "http.response.start", "status": 204, "headers": [
                (b"x-jikimao-ready", self.ready), (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": b""})
            return
        if (kind == "websocket" or
                (kind == "http" and scope.get("method") != "OPTIONS"
                 and (self.portable or scope["path"].startswith("/api/jkm/") or scope.get("method") not in {"GET", "HEAD"}))):
            supplied = dict(scope.get("headers", [])).get(b"x-jikimao-desktop", b"")
            if not self.secret or not hmac.compare_digest(supplied, self.secret):
                if kind == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await send({"type": "http.response.start", "status": 403, "headers": []})
                    await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)
