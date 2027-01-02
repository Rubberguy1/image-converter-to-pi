"""Quick loading of the web app: its scripts and styles as the .gz files made when it
was built (frontend/vite.config.js), kept by the browser for good.

Compressing on the fly would stall the panel; sending them as they are takes three
times the wifi."""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import FileResponse

_ASSET = re.compile(r"/assets/([\w-][\w.-]*)")
_FOREVER = "public, max-age=31536000, immutable"  # the name changes with the contents


class Precompressed:
    """In front of whatever serves `dist`. Only ever answers with dist/assets/*.gz."""

    def __init__(self, app, dist: Path) -> None:
        self.app = app
        self._assets = dist / "assets"

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD") or scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        asset = _ASSET.fullmatch(scope["path"])
        if asset and "gzip" in Headers(scope=scope).get("accept-encoding", ""):
            packed = self._assets / f"{asset[1]}.gz"
            if packed.is_file():
                kind = mimetypes.guess_type(asset[1])[0] or "application/octet-stream"
                headers = {"Content-Encoding": "gzip", "Vary": "Accept-Encoding", "Cache-Control": _FOREVER}
                return await FileResponse(packed, media_type=kind, headers=headers)(scope, receive, send)

        async def send_with_age(message) -> None:
            if message["type"] == "http.response.start" and message["status"] == 200:
                headers = MutableHeaders(scope=message)
                if headers.get("content-type", "").startswith("text/html"):
                    headers["Cache-Control"] = "no-cache"  # names the current assets: ask every time
                elif asset:
                    headers["Cache-Control"] = _FOREVER
                    headers.add_vary_header("Accept-Encoding")
            await send(message)

        await self.app(scope, receive, send_with_age)
