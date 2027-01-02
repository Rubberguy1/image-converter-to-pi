"""The service starts before the wifi: nothing may give up or raise false alarms."""
import asyncio
import errno
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import app.integrations.discord as bridge_mod
import app.integrations.gameservers as monitor_mod


@pytest.fixture
def discord(monkeypatch):
    """discord.py's outline. `outcomes` says how each connection attempt ends."""
    class LoginFailure(Exception): ...
    class PrivilegedIntentsRequired(Exception): ...

    fake = SimpleNamespace(outcomes=[], clients=[], waits=[], LoginFailure=LoginFailure,
                           PrivilegedIntentsRequired=PrivilegedIntentsRequired,
                           Intents=SimpleNamespace(none=lambda: SimpleNamespace()))

    class Client:
        user, guilds = "Pip", []

        def __init__(self, intents):
            self.handlers, self.closed = {}, False
            fake.clients.append(self)

        def event(self, fn):
            self.handlers[fn.__name__] = fn

        async def start(self, token):
            outcome = fake.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            await self.handlers["on_ready"]()

        async def close(self):
            self.closed = True

    async def sleep(seconds):
        fake.waits.append(seconds)

    fake.Client = Client
    monkeypatch.setattr(bridge_mod, "discord", fake)
    monkeypatch.setattr(bridge_mod.asyncio, "sleep", sleep)
    return fake


def test_discord_keeps_trying_until_the_network_is_up(discord):
    discord.outcomes = [OSError("no route")] * 6 + [None]
    bridge = bridge_mod.DiscordBridge(Mock())
    asyncio.run(bridge._run())
    assert bridge.status()["connected"] and bridge.status()["error"] is None
    assert discord.waits == [5, 10, 20, 40, 60, 60]
    assert all(c.closed for c in discord.clients[:-1])


def test_discord_stops_at_a_wrong_token(discord):
    discord.outcomes = [discord.LoginFailure("Improper token")]
    bridge = bridge_mod.DiscordBridge(Mock())
    asyncio.run(bridge._run())
    assert discord.waits == [] and "Improper token" in bridge.status()["error"]


UP = {"srv_name": "s", "map": "m", "players": 1, "max": 8, "game": "g"}


@pytest.mark.parametrize("no_network", [
    OSError(errno.ENETUNREACH, "Network is unreachable"),
    socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"),
])
def test_no_network_is_not_news_about_a_game_server(monkeypatch, tmp_path, no_network):
    monkeypatch.setattr(monitor_mod, "CONFIG_FILE", tmp_path / "gameservers.json")
    notif = Mock()
    monitor = monitor_mod.GameServerMonitor(notif)
    server = monitor.add_server("Valheim", "10.0.0.5", 2457)

    def poll(result):
        async def query(host, port):
            if isinstance(result, Exception):
                raise result
            return result
        monitor.query = query
        asyncio.run(monitor._poll_one(server))
        return [c.kwargs["title"] for c in notif.add.call_args_list]

    assert poll(no_network) == [] and monitor._state[server.id]["error"]
    assert poll(UP) == []             # the first real answer is the baseline
    assert poll(no_network) == []     # the wifi drops
    assert poll(UP) == []
    assert poll(TimeoutError()) == ["Valheim offline"]
    assert poll(UP) == ["Valheim offline", "Valheim online"]
