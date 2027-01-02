"""Discord bot → notifications.

A small bot (discord.py) that sits in your server and raises a panel
notification when you're mentioned, when someone DMs the bot, or when anything
is posted in channels you watch. Bots can only see servers they've been invited
to and DMs sent *to the bot* — Discord doesn't let a bot read your personal
DMs from other people (use the browser extension's notification forwarding for
those).

Setup (one time): https://discord.com/developers/applications → New Application
→ Bot → Reset Token (paste it in Settings ▸ Discord) → enable the MESSAGE
CONTENT intent → OAuth2 ▸ URL Generator: scope `bot`, permissions "View
Channels" + "Read Message History" → open the URL to invite it to your server.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict, dataclass, field

try:
    import discord  # discord.py
except ImportError:  # keeps the app running if the dep isn't installed yet
    discord = None

from .. import storage
from ..config import DATA_DIR

log = logging.getLogger(__name__)

CONFIG_FILE = DATA_DIR / "discord.json"
COLOR = "#5865F2"


@dataclass
class DiscordSettings:
    enabled: bool = False
    token: str = ""
    user_id: str = ""                 # your Discord user id (Developer Mode → Copy User ID)
    notify_mentions: bool = True      # @you (or a role you have) in a server
    notify_dms: bool = True           # DMs sent to the bot
    notify_everyone: bool = False     # @everyone / @here
    watch_channels: list = field(default_factory=list)  # channel ids: every message
    max_length: int = 120


def _load() -> DiscordSettings:
    try:
        d = json.loads(CONFIG_FILE.read_text())
        return DiscordSettings(
            enabled=bool(d.get("enabled", False)),
            token=str(d.get("token", "")),
            user_id=str(d.get("user_id", "")),
            notify_mentions=bool(d.get("notify_mentions", True)),
            notify_dms=bool(d.get("notify_dms", True)),
            notify_everyone=bool(d.get("notify_everyone", False)),
            watch_channels=[str(c) for c in d.get("watch_channels", [])],
            max_length=int(d.get("max_length", 120)),
        )
    except Exception:
        return DiscordSettings()


class DiscordBridge:
    def __init__(self, notifications) -> None:
        self._notif = notifications
        self._cfg = _load()
        self._client = None
        self._task: asyncio.Task | None = None
        self._error: str | None = None
        self._connected = False
        self._bot_name = ""
        self._guilds = 0
        self._last_event = ""

    @property
    def available(self) -> bool:
        return discord is not None

    # --- lifecycle ---
    async def start(self) -> None:
        if self._cfg.enabled and self._cfg.token:
            self._launch()

    async def stop(self) -> None:
        await self._shutdown()

    def _launch(self) -> None:
        if not self.available:
            self._error = "discord.py is not installed (pip install discord.py, or run deploy/update.sh)"
            return
        self._error = None
        self._task = asyncio.create_task(self._run(), name="discord")

    async def _shutdown(self) -> None:
        client, task = self._client, self._task
        self._client, self._task = None, None
        self._connected = False
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _run(self) -> None:
        """Stay connected. discord.py reconnects by itself once it has been online,
        but gives up if the first try fails, as it does when the panel starts
        before the wifi. Only a problem with the bot itself is final."""
        wait = 5
        while True:
            try:
                await self._connect()
                return  # closed on purpose
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connected = False
                self._error = f"{type(exc).__name__}: {exc}"
                log.warning("discord: %s", self._error)
                if isinstance(exc, (discord.LoginFailure, discord.PrivilegedIntentsRequired)):
                    return
            try:
                await self._client.close()
            except Exception:
                pass
            await asyncio.sleep(wait)
            wait = min(60, wait * 2)

    async def _connect(self) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        intents.dm_messages = True
        intents.message_content = True
        client = discord.Client(intents=intents)
        self._client = client
        bridge = self

        @client.event
        async def on_ready():
            bridge._connected = True
            bridge._bot_name = str(client.user)
            bridge._guilds = len(client.guilds)
            bridge._error = None
            log.info("discord: connected as %s (%d servers)", client.user, len(client.guilds))

        @client.event
        async def on_disconnect():
            bridge._connected = False

        @client.event
        async def on_message(message):
            try:
                bridge._handle(message)
            except Exception:
                log.exception("discord: message handling failed")

        await client.start(self._cfg.token)

    # --- events ---
    def _handle(self, message) -> None:
        client = self._client
        if client is None or message.author == client.user or message.author.bot:
            return
        cfg = self._cfg
        is_dm = message.guild is None
        text = (message.clean_content or "").strip()
        if not text and message.attachments:
            text = f"[{len(message.attachments)} attachment(s)]"
        if not text and message.embeds:
            text = "[embed]"
        reason = None
        if is_dm:
            if cfg.notify_dms:
                reason = "dm"
        else:
            cid = str(message.channel.id)
            me = cfg.user_id.strip()
            mentioned = bool(me) and any(str(u.id) == me for u in message.mentions)
            if not mentioned and me and message.guild is not None:
                member = message.guild.get_member(int(me)) if me.isdigit() else None
                if member and any(r in member.roles for r in message.role_mentions):
                    mentioned = True
            if cfg.notify_mentions and mentioned:
                reason = "mention"
            elif cfg.notify_everyone and message.mention_everyone:
                reason = "everyone"
            elif cid in cfg.watch_channels:
                reason = "channel"
        if reason is None:
            return
        where = "DM" if is_dm else f"#{getattr(message.channel, 'name', 'channel')}"
        title = f"{message.author.display_name} · {where}"
        self._last_event = f"{reason}: {title}"
        self._notif.add(
            title=title[:60],
            message=text[: max(20, cfg.max_length)],
            source="discord",
            color=COLOR,
            priority=1 if reason in ("dm", "mention") else 0,
        )

    # --- API ---
    def status(self) -> dict:
        cfg = asdict(self._cfg)
        cfg["token_set"] = bool(self._cfg.token)
        cfg.pop("token", None)
        return {
            "available": self.available,
            "settings": cfg,
            "connected": self._connected,
            "bot": self._bot_name,
            "servers": self._guilds,
            "error": self._error,
            "last_event": self._last_event,
        }

    async def update_settings(self, patch: dict) -> dict:
        c = self._cfg
        if "enabled" in patch and patch["enabled"] is not None:
            c.enabled = bool(patch["enabled"])
        if patch.get("token"):  # blank = keep the stored token
            c.token = str(patch["token"]).strip()
        if "user_id" in patch and patch["user_id"] is not None:
            c.user_id = str(patch["user_id"]).strip()
        for k in ("notify_mentions", "notify_dms", "notify_everyone"):
            if k in patch and patch[k] is not None:
                setattr(c, k, bool(patch[k]))
        if isinstance(patch.get("watch_channels"), list):
            c.watch_channels = [str(x).strip() for x in patch["watch_channels"] if str(x).strip()]
        if patch.get("max_length") is not None:
            c.max_length = max(20, min(400, int(patch["max_length"])))
        try:
            storage.save(CONFIG_FILE, json.dumps(asdict(c), indent=2))
        except Exception as exc:
            log.warning("could not persist discord settings: %s", exc)
        # Apply: (re)connect with the new token/state.
        await self._shutdown()
        self._error = None
        if c.enabled and c.token:
            self._launch()
        return self.status()
