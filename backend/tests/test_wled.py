"""WLED sync with the real player and pretend lights. A tick is one poll."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from app.display.player import Player
from app.imaging import Frame
from app.integrations.wled import WledSync

ART = [Frame(Image.new("RGB", (4, 4)))]


class Lights:
    """Takes the place of WledClient. `sent` is what the sync told them."""

    def __init__(self, on=True):
        self.on, self.reachable, self.sent = on, True, []
        self.meanwhile = lambda: None  # happens while a request is under way

    async def get_on(self):
        on = self.on if self.reachable else None
        self.meanwhile()
        return on

    async def set_on(self, on):
        if self.reachable:
            self.on = on
            self.sent.append(on)
        return self.reachable

    async def aclose(self):
        pass


@pytest.fixture
def home():
    """Call it with the sync direction and how things are when syncing starts."""

    def start(direction, lights_on=True, playing=True):
        player, lights = Player(Mock()), Lights(lights_on)
        if playing:
            player.set_music(ART, "song")
        sync = WledSync(player, SimpleNamespace(
            wled_base_url="http://lights", wled_sync_direction=direction, wled_poll_seconds=3))
        sync._client, sync._enabled = lights, True

        def tick(times=1):
            for _ in range(times):
                asyncio.run(sync._tick())
            return lights.on, player.is_active()

        return SimpleNamespace(player=player, lights=lights, sync=sync, tick=tick)

    return start


BOTH_ON, BOTH_OFF = (True, True), (False, False)


def test_mirror_music_pauses_and_goes_on(home):
    h = home("mirror")
    assert h.tick(2) == BOTH_ON
    h.player.clear_music()
    assert h.tick(3) == BOTH_OFF
    assert not h.player.is_asleep()  # blank, but ready for the next song
    h.player.set_music(ART, "next song")
    assert h.tick(3) == BOTH_ON


def test_mirror_lights_switched_by_hand(home):
    h = home("mirror")
    h.tick()
    h.lights.on = False
    assert h.tick(2) == BOTH_OFF
    h.player.set_music(ART, "next song")
    assert h.tick(2) == BOTH_OFF  # somebody wanted it dark
    h.lights.on = True
    assert h.tick(2) == BOTH_ON


def test_mirror_sleep_and_wake_buttons(home):
    h = home("mirror")
    h.tick()
    h.player.sleep()
    assert h.tick(2) == BOTH_OFF
    h.player.wake()
    assert h.tick(2) == BOTH_ON
    h.player.sleep()
    h.tick(2)
    h.lights.on = True  # the lights wake it too
    assert h.tick(2) == BOTH_ON


def test_mirror_lights_switched_on_while_the_panel_is_blank(home):
    h = home("mirror")
    h.tick()
    h.player.clear_music()
    h.tick(2)
    h.lights.on = True
    assert h.tick(3) == (True, False)  # nothing to show, but they stay on


@pytest.mark.parametrize("lights_on", [True, False])
def test_mirror_starts_from_the_lights(home, lights_on):
    """Also with a blank panel, as when the Pi has just started."""
    h = home("mirror", lights_on, playing=False)
    assert h.tick(2) == (lights_on, False)
    assert h.lights.sent == []
    h.player.set_music(ART, "song")
    assert h.tick(2) == (lights_on, lights_on)


@pytest.mark.parametrize("direction", ["mirror", "wled_follows_panel"])
def test_lights_that_missed_it_are_told_again(home, direction):
    h = home(direction)
    h.tick(2)
    h.player.clear_music()
    get_on = h.lights.get_on

    async def then_lost():
        on = await get_on()
        h.lights.reachable = False
        return on

    h.lights.get_on = then_lost
    h.tick()
    assert h.lights.on and "cannot reach" in h.sync.status()["error"]
    h.lights.get_on, h.lights.reachable = get_on, True
    assert h.tick(2) == BOTH_OFF
    assert h.sync.status()["error"] is None
    assert not h.player.is_asleep()


def test_panel_follows_the_lights(home):
    h = home("panel_follows_wled")
    h.lights.on = False
    assert h.tick(2) == BOTH_OFF
    h.lights.on = True
    assert h.tick(2) == BOTH_ON
    h.player.clear_music()
    assert h.tick(2) == (True, False)
    assert h.lights.sent == []


def test_lights_follow_the_panel(home):
    h = home("wled_follows_panel", lights_on=False)
    assert h.tick(2) == BOTH_ON
    h.lights.on = False  # by hand: the panel doesn't care
    assert h.tick(2) == (False, True)
    h.player.clear_music()
    h.tick()
    h.player.set_music(ART, "next song")
    assert h.tick() == BOTH_ON


def test_switched_off_while_the_lights_are_asked(home):
    h = home("mirror", lights_on=False)
    h.lights.meanwhile = lambda: h.sync.configure(False)
    h.tick()
    assert not h.player.is_asleep()
