"""Loopback transport for the packaged server. Never put secrets in URLs."""

import asyncio
import json
import logging
import os
import secrets
import socket
from contextlib import asynccontextmanager, suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import NamedTemporaryFile

import uvicorn
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

from .settings import ServerSettings

PROTOCOL = 1


class DesktopAuth:
    def __init__(self, app, credentials, origins):
        self.app = app
        self.credentials = credentials
        self.origins = origins

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        allowed = origin is None or origin in self.origins
        if kind == "websocket":
            protocols = scope.get("subprotocols", [])
            if (
                not allowed
                or "bumblehive" not in protocols
                or not any(token in protocols for token in self.credentials.tokens)
            ):
                return await send({"type": "websocket.close", "code": 1008})
            scope["desktop"] = True
        elif scope["method"] != "OPTIONS" and scope["path"] != "/desktop/identity":
            if not allowed or not any(
                secrets.compare_digest(
                    headers.get("authorization", "").encode(),
                    f"Bearer {token}".encode(),
                )
                for token in self.credentials.tokens
            ):
                return await PlainTextResponse("Unauthorized", 401)(
                    scope, receive, send
                )
        await self.app(scope, receive, send)


class Credentials:
    def __init__(self, directory: Path):
        self.path = directory / "session.json"
        self.instance = secrets.token_hex(24)
        self.tokens = []

    def rotate(self):
        token = secrets.token_hex(32)
        with NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w") as f:
            json.dump(
                dict(
                    instance=self.instance,
                    protocol=PROTOCOL,
                    pid=os.getpid(),
                    token=token,
                ),
                f,
            )
        Path(f.name).replace(self.path)
        self.tokens = [token, *self.tokens[:1]]

    async def renew(self):
        while True:
            await asyncio.sleep(300)
            self.rotate()


def desktop_app(app, credentials, origins):
    from .routes.deliveries import desktop_router
    from .routes.settings import desktop_skills

    app.include_router(desktop_router)
    app.include_router(desktop_skills)
    app.add_middleware(DesktopAuth, credentials=credentials, origins=origins)
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            credentials.rotate()
            renew = asyncio.create_task(credentials.renew())
            try:
                yield
            finally:
                renew.cancel()
                with suppress(asyncio.CancelledError):
                    await renew
                credentials.path.unlink(missing_ok=True)

    app.router.lifespan_context = lifespan

    @app.get("/desktop/identity")
    async def identity():
        return {
            "instance": credentials.instance,
            "protocol": PROTOCOL,
        }


def serve(directory: Path):
    from .app import create_app

    settings = ServerSettings.from_env()
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", settings.port))
        sock.listen()
        app = create_app(scheduling=True)
        handler = RotatingFileHandler(
            directory / "server.log",
            maxBytes=2_000_000,
            backupCount=2,
            encoding="utf-8",
        )
        logging.basicConfig(handlers=[handler], level=logging.INFO, force=True)
        server = uvicorn.Server(
            uvicorn.Config(app, log_config=None, access_log=False, lifespan="on")
        )
        desktop_app(app, Credentials(directory), settings.allowed_origins)
        server.run(sockets=[sock])
