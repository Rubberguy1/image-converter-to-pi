"""HTTP API for the matrix controller."""
from __future__ import annotations

import asyncio
import io
import logging
import socket
import time

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

from .. import perf, power, settings_store, updater
from ..config import settings
from ..display import Player, send_live
from ..imaging import Frame, render_to_frames, simulate_bit_depth
from ..library import LibraryStore, MediaItem
from ..library.store import RenderSettings
from ..music import MusicPoller, record_levels, record_now_playing

router = APIRouter()

_MAX_UPLOAD = 25 * 1024 * 1024  # 25 MB
_ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}


# --- request/response models ---
class CropIn(BaseModel):
    x: float = Field(0.0, ge=0, le=1)
    y: float = Field(0.0, ge=0, le=1)
    w: float = Field(1.0, gt=0, le=1)
    h: float = Field(1.0, gt=0, le=1)


class WindowIn(BaseModel):
    # Pixel-lock window in source pixels; x/y may be negative or overflow.
    x: int = Field(..., ge=-8192, le=8192)
    y: int = Field(..., ge=-8192, le=8192)
    w: int = Field(..., gt=0, le=8192)
    h: int = Field(..., gt=0, le=8192)


class SettingsIn(BaseModel):
    fit: str = "cover"
    crop: CropIn | None = None
    brightness: float = Field(1.0, ge=0.1, le=3.0)
    contrast: float = Field(1.0, ge=0.1, le=3.0)
    saturation: float = Field(1.0, ge=0.0, le=3.0)
    nearest: bool = False
    window: WindowIn | None = None

    def to_render_settings(self) -> RenderSettings:
        return RenderSettings(
            fit=self.fit,
            crop=self.crop.model_dump() if self.crop else None,
            brightness=self.brightness,
            contrast=self.contrast,
            saturation=self.saturation,
            nearest=self.nearest,
            window=[self.window.x, self.window.y, self.window.w, self.window.h]
            if self.window
            else None,
        )


class MusicConfigIn(BaseModel):
    provider: str = "none"
    enabled: bool = False
    spin: bool | None = None  # spinning-CD album-art effect; None = leave unchanged


class NowPlayingIn(BaseModel):
    """A now-playing update pushed by an external source (browser extension)."""
    playing: bool = False
    title: str = ""
    artist: str = ""
    album: str = ""
    art_url: str | None = None
    art_b64: str | None = None  # base64 image bytes (preferred over art_url)
    source: str | None = None   # informational, e.g. the tab's hostname


class NotificationIn(BaseModel):
    """A notification pushed by any source (Discord bot, game server, etc.)."""
    title: str = ""
    message: str = ""
    source: str = "app"
    color: str = "#ffb62e"
    duration: float | None = Field(default=None, ge=1, le=120)
    priority: int = Field(default=0, ge=0, le=10)


class NotifSettingsIn(BaseModel):
    enabled: bool | None = None
    default_duration: float | None = Field(default=None, ge=1, le=120)
    muted_sources: list[str] | None = None
    min_priority: int | None = Field(default=None, ge=0, le=10)


class GameServerIn(BaseModel):
    name: str = ""
    host: str
    query_port: int = Field(ge=1, le=65535)


class GameServerPatch(BaseModel):
    name: str | None = None
    host: str | None = None
    query_port: int | None = Field(default=None, ge=1, le=65535)
    enabled: bool | None = None


class GsSettingsIn(BaseModel):
    poll_seconds: float | None = Field(default=None, ge=5, le=3600)
    notify_online: bool | None = None
    notify_offline: bool | None = None
    notify_join: bool | None = None
    notify_leave: bool | None = None


class DiscordSettingsIn(BaseModel):
    enabled: bool | None = None
    token: str | None = None          # blank/None = keep the stored token
    user_id: str | None = None
    notify_mentions: bool | None = None
    notify_dms: bool | None = None
    notify_everyone: bool | None = None
    watch_channels: list[str] | None = None
    max_length: int | None = Field(default=None, ge=20, le=400)


class WledConfigIn(BaseModel):
    enabled: bool = False
    base_url: str | None = None
    direction: str | None = None  # panel_follows_wled | wled_follows_panel | mirror


class SettingsUpdate(BaseModel):
    # Panel geometry / hardware.
    matrix_panels_wide: int | None = Field(None, ge=1, le=16)
    matrix_panels_tall: int | None = Field(None, ge=1, le=16)
    matrix_panel_cols: int | None = Field(None, ge=8, le=128)
    matrix_panel_rows: int | None = Field(None, ge=8, le=128)
    matrix_orientation: int | None = None  # 0/90/180/270
    # Multi-panel wiring + per-panel order/rotation.
    matrix_chain_length: int | None = Field(None, ge=0, le=32)
    matrix_parallel: int | None = Field(None, ge=0, le=3)
    matrix_panel_map: list | None = None
    matrix_panel_type: str | None = None
    matrix_gpio_slowdown: int | None = Field(None, ge=0, le=6)
    matrix_hardware_mapping: str | None = None
    matrix_brightness: int | None = Field(None, ge=0, le=100)
    matrix_pwm_bits: int | None = Field(None, ge=1, le=11)
    matrix_pwm_lsb_nanoseconds: int | None = Field(None, ge=50, le=500)
    matrix_limit_refresh_rate_hz: int | None = Field(None, ge=0, le=1000)
    # The library aborts on values outside these ranges, taking the service down.
    matrix_pwm_dither_bits: int | None = Field(None, ge=0, le=2)
    matrix_slowdown_data: int | None = Field(None, ge=-1, le=60)
    matrix_slowdown_clock: int | None = Field(None, ge=-1, le=60)
    # Music provider credentials / connection details. Blank secret = unchanged.
    plex_base_url: str | None = None
    plex_token: str | None = None
    vlc_base_url: str | None = None
    vlc_password: str | None = None
    lastfm_api_key: str | None = None
    lastfm_user: str | None = None
    # WLED connection.
    wled_base_url: str | None = None
    wled_sync_direction: str | None = None
    # Weather widget location.
    weather_lat: float | None = None
    weather_lon: float | None = None
    weather_unit: str | None = None


class BrightnessIn(BaseModel):
    value: int = Field(..., ge=0, le=100)


# --- accessors ---
def _library(req: Request) -> LibraryStore:
    return req.app.state.library


def _player(req: Request) -> Player:
    return req.app.state.player


def _poller(req: Request) -> MusicPoller:
    return req.app.state.poller


def _wled(req: Request):
    return req.app.state.wled


def _item_json(item: MediaItem) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "ext": item.ext,
        "animated": item.animated,
        "width": item.width,
        "height": item.height,
        "created_at": item.created_at,
        "settings": {
            "fit": item.settings.fit,
            "crop": item.settings.crop,
            "brightness": item.settings.brightness,
            "contrast": item.settings.contrast,
            "saturation": item.settings.saturation,
        },
        "thumb_url": f"/api/media/{item.id}/thumb",
    }


def _require(req: Request, media_id: str) -> MediaItem:
    item = _library(req).get(media_id)
    if not item:
        raise HTTPException(404, "media not found")
    return item


def _simulate_panel(frames: list[Frame]) -> list[Frame]:
    """Apply the configured PWM colour-depth simulation so previews show what the
    panel will actually look like (only changes anything below 8 bits)."""
    bits = settings.matrix_pwm_bits
    if bits >= 11:
        return frames
    return [Frame(simulate_bit_depth(f.image, bits), f.duration_ms) for f in frames]


def _frames_response(frames) -> Response:
    """Encode panel frames as an animated GIF (multi-frame) or PNG (single)."""
    buf = io.BytesIO()
    if len(frames) > 1:
        images = [f.image for f in frames]
        durations = [f.duration_ms for f in frames]
        images[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=images[1:],
            duration=durations,
            loop=0,
            disposal=2,
        )
        return Response(buf.getvalue(), media_type="image/gif")
    frames[0].image.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png")


# --- media library ---
@router.post("/media")
async def upload_media(req: Request, file: UploadFile = File(...)):
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(400, f"unsupported file type: .{ext}")
    data = await file.read()
    if len(data) > _MAX_UPLOAD:
        raise HTTPException(413, "file too large (max 25 MB)")
    try:
        item = _library(req).add(data, file.filename or f"upload.{ext}")
    except Exception as exc:
        raise HTTPException(400, f"invalid image: {exc}")
    return _item_json(item)


@router.get("/media")
async def list_media(req: Request):
    return [_item_json(i) for i in _library(req).list()]


@router.get("/media/{media_id}/thumb")
async def media_thumb(req: Request, media_id: str):
    item = _require(req, media_id)
    if not item.thumb_path.exists():
        raise HTTPException(404, "thumbnail missing")
    return Response(item.thumb_path.read_bytes(), media_type="image/png")


@router.get("/media/{media_id}/original")
async def media_original(req: Request, media_id: str):
    item = _require(req, media_id)
    mime = "image/gif" if item.ext == "gif" else f"image/{item.ext}"
    return Response(item.original_path.read_bytes(), media_type=mime)


@router.post("/media/{media_id}/preview")
async def media_preview(
    req: Request,
    media_id: str,
    body: SettingsIn,
    w: int | None = None,
    h: int | None = None,
):
    """Render with the given settings so the UI can preview it. Defaults to the
    panel size (with colour-depth simulation); pass w/h to render at an arbitrary
    tile size (e.g. an image widget's box within a scene)."""
    item = _require(req, media_id)
    tile = bool(w and h)
    target = (w, h) if tile else settings.content_size
    opts = body.to_render_settings().to_options(*target)

    def render():
        frames = render_to_frames(item.original_path, opts)
        return _frames_response(frames if tile else _simulate_panel(frames))

    async with _scene(req).preview_lock:  # in order: a slow old preview must not replace a newer one
        return await asyncio.to_thread(render)


@router.put("/media/{media_id}/settings")
async def update_media_settings(req: Request, media_id: str, body: SettingsIn):
    item = _library(req).update_settings(media_id, body.to_render_settings())
    if not item:
        raise HTTPException(404, "media not found")
    return _item_json(item)


@router.delete("/media/{media_id}")
async def delete_media(req: Request, media_id: str):
    player = _player(req)
    showing = player.now_showing()
    if showing.media_id == media_id:
        player.stop()
    if not _library(req).delete(media_id):
        raise HTTPException(404, "media not found")
    return {"ok": True}


# --- display control ---
# The fixed paths come before "/display/{media_id}", which would take them too.
@router.post("/display/stop")
async def display_stop(req: Request):
    """Blank the panel. The active scene is switched off, or it would be drawn
    again at once. Music sync stays on: its next track shows again."""
    _player(req).stop()  # first, or an older picture would flash up
    if _scene(req).scene.enabled:
        _scene(req).set_enabled(False)
    return {"ok": True}


@router.post("/display/sleep")
async def display_sleep(req: Request):
    _player(req).sleep()
    return {"ok": True, "asleep": True}


@router.post("/display/wake")
async def display_wake(req: Request):
    _player(req).wake()
    return {"ok": True, "asleep": False}


@router.post("/display/{media_id}")
async def display_media(req: Request, media_id: str, body: SettingsIn | None = None):
    item = _require(req, media_id)
    if body is not None:
        _library(req).update_settings(media_id, body.to_render_settings())
        item = _require(req, media_id)
    # An explicit manual push wins: turn off music sync so the image actually
    # shows (otherwise music mode would keep the panel on album art).
    poller = _poller(req)
    music_disabled = False
    if poller.status()["enabled"]:
        poller.configure("none", False)
        music_disabled = True
    opts = item.settings.to_options(*settings.content_size)
    frames = render_to_frames(item.original_path, opts)
    _player(req).play(frames, item.name, media_id=item.id)
    return {
        "ok": True,
        "frames": len(frames),
        "animated": len(frames) > 1,
        "music_disabled": music_disabled,
    }


@router.get("/display/current")
async def display_current(req: Request):
    """Live mirror of what's on the panel right now (animated GIF if animated,
    e.g. a spinning album disc). 204 when the panel is blank."""
    frames = await asyncio.to_thread(_player(req).current_frames)
    if not frames:
        return Response(status_code=204)
    resp = await asyncio.to_thread(lambda: _frames_response(_simulate_panel(frames)))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.websocket("/display/live")
async def display_live(ws: WebSocket):
    """What's on the panel, as it happens (see display/live.py)."""
    await send_live(ws, ws.app.state.player)


@router.post("/brightness")
async def set_brightness(req: Request, body: BrightnessIn):
    _player(req).set_brightness(body.value)
    return {"ok": True, "value": body.value}


@router.websocket("/stream/ws")
async def stream_ws(ws: WebSocket):
    """Live screen mirror: the browser captures + crops + downscales the screen
    and streams panel-sized PNG frames here; each is pushed to the matrix. The
    Pi only ever receives the tiny cropped frames, never the whole screen."""
    await ws.accept()
    player = ws.app.state.player
    try:
        while True:
            data = await ws.receive_bytes()
            try:
                img = Image.open(io.BytesIO(data)).convert("RGB")
            except Exception:
                continue  # skip malformed frames
            target = settings.content_size
            if img.size != target:
                img = img.resize(target, Image.LANCZOS)
            player.set_live(img)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("screen stream error")
    finally:
        player.clear_live()


# --- WLED power sync ---
@router.get("/wled")
async def wled_status(req: Request):
    return _wled(req).status()


@router.post("/wled")
async def wled_configure(req: Request, body: WledConfigIn):
    try:
        _wled(req).configure(body.enabled, body.base_url, body.direction)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _wled(req).status()


# --- music ---
@router.get("/music")
async def music_status(req: Request):
    return _poller(req).status()


@router.post("/music")
async def music_configure(req: Request, body: MusicConfigIn):
    try:
        _poller(req).configure(body.provider, body.enabled, spin=body.spin)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _poller(req).status()


# --- notifications ---
def _notifications(req: Request):
    return req.app.state.notifications


@router.get("/notifications")
async def notifications_state(req: Request):
    return _notifications(req).state()


@router.post("/notifications")
async def notifications_push(req: Request, body: NotificationIn):
    """Raise a notification. Any source can call this. Returns the queued item,
    or {queued: false} if it was filtered out (disabled / muted / low priority)."""
    if not (body.title or body.message):
        raise HTTPException(400, "title or message required")
    n = _notifications(req).add(
        title=body.title, message=body.message, source=body.source,
        color=body.color, duration=body.duration, priority=body.priority,
    )
    return {"queued": n is not None, "id": n.id if n else None}


@router.post("/notifications/test")
async def notifications_test(req: Request):
    _notifications(req).add(
        title="Test notification",
        message="If you can read this, pop-ups are working.",
        source="test", color="#ffb62e",
    )
    return {"ok": True}


@router.put("/notifications/settings")
async def notifications_settings(req: Request, body: NotifSettingsIn):
    patch = body.model_dump(exclude_none=True)
    return _notifications(req).update_settings(patch)


@router.delete("/notifications")
async def notifications_clear(req: Request):
    _notifications(req).dismiss(None)
    return {"ok": True}


@router.delete("/notifications/{nid}")
async def notifications_dismiss(req: Request, nid: int):
    _notifications(req).dismiss(nid)
    return {"ok": True}


# --- game servers (Steam / Source A2S) ---
# --- Discord bridge ---
@router.get("/discord")
async def discord_status(req: Request):
    return req.app.state.discord.status()


@router.put("/discord/settings")
async def discord_settings(req: Request, body: DiscordSettingsIn):
    return await req.app.state.discord.update_settings(body.model_dump(exclude_unset=True))


def _gameservers(req: Request):
    return req.app.state.gameservers


@router.get("/gameservers")
async def gameservers_status(req: Request):
    return _gameservers(req).status()


@router.post("/gameservers")
async def gameservers_add(req: Request, body: GameServerIn):
    s = _gameservers(req).add_server(body.name, body.host, body.query_port)
    return {"id": s.id}


@router.put("/gameservers/settings")
async def gameservers_settings(req: Request, body: GsSettingsIn):
    return _gameservers(req).update_settings(body.model_dump(exclude_none=True))


@router.put("/gameservers/{sid}")
async def gameservers_update(req: Request, sid: int, body: GameServerPatch):
    s = _gameservers(req).update_server(sid, body.model_dump(exclude_none=True))
    if s is None:
        raise HTTPException(404, "no such server")
    return {"ok": True}


@router.delete("/gameservers/{sid}")
async def gameservers_delete(req: Request, sid: int):
    if not _gameservers(req).remove_server(sid):
        raise HTTPException(404, "no such server")
    return {"ok": True}


@router.post("/gameservers/{sid}/test")
async def gameservers_test(req: Request, sid: int):
    return await _gameservers(req).test(sid)


@router.post("/music/nowplaying")
async def music_now_playing(body: NowPlayingIn):
    """Ingest a now-playing update pushed by an external source (the browser
    extension). Stored regardless of the active provider; only surfaced on the
    panel when the 'browser' provider is selected and music sync is enabled."""
    record_now_playing(
        playing=body.playing,
        title=body.title,
        artist=body.artist,
        album=body.album,
        art_url=body.art_url,
        art_b64=body.art_b64,
    )
    return {"ok": True}


# --- user-editable settings (credentials) ---
@router.get("/settings")
async def get_settings(req: Request):
    return {**settings_store.public_view(), "matrix_unsupported": req.app.state.matrix.unsupported}


_MUSIC_KEYS = {"plex_base_url", "plex_token", "vlc_base_url", "vlc_password",
               "lastfm_api_key", "lastfm_user"}
_WLED_KEYS = {"wled_base_url", "wled_sync_direction"}


@router.put("/settings")
async def update_settings(req: Request, body: SettingsUpdate):
    payload = body.model_dump(exclude_unset=True)
    view = settings_store.update(payload)
    keys = set(payload)

    # Apply what we can without a restart.
    if "matrix_brightness" in keys:
        _player(req).set_brightness(settings.matrix_brightness)

    if keys & _MUSIC_KEYS:
        poller = _poller(req)
        st = poller.status()
        # Rebuild the provider with the new credentials — keeping the current
        # provider and enabled state — so a token/URL change applies immediately
        # with no app restart. Lazy connect means this never blocks or hard-fails
        # on a bad token, so a save is never lost.
        try:
            poller.configure(st["provider"], st["enabled"])
        except Exception as exc:
            log.warning("music reconfigure after credential change failed: %s", exc)

    if keys & _WLED_KEYS:
        wled = _wled(req)
        st = wled.status()
        try:
            wled.configure(st["enabled"], settings.wled_base_url,
                           settings.wled_sync_direction)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    view["restart_required"] = bool(keys & settings_store.RESTART_FIELDS)
    return view


# --- custom scene / widgets ---
class SceneEnableIn(BaseModel):
    enabled: bool


class SceneValueIn(BaseModel):
    name: str
    value: str | int | float | None = None


def _scene(req: Request):
    return req.app.state.scene


@router.get("/scene")
async def get_scene(req: Request):
    runner = _scene(req)
    return {"scene": runner.scene.to_json(), "status": runner.status()}


@router.put("/scene")
async def put_scene(req: Request, body: dict):
    """Replace the scene. With `revision` (from any scene answer) it is an edit of
    that version: refused when the scene has changed since, and the switches stay
    as they are. Without it, everything is replaced as sent."""
    from ..scene import Scene

    runner = _scene(req)
    try:
        scene = Scene.from_json(body)
    except Exception as exc:
        raise HTTPException(400, f"invalid scene: {exc}")
    if body.get("revision") is not None:
        if body["revision"] != runner.scene.revision():
            raise HTTPException(409, "the scene was changed somewhere else in the meantime")
        scene.enabled = runner.scene.enabled
        scene.music["enabled"] = runner.music_mode()
    runner.set_scene(scene)
    return {"scene": runner.scene.to_json(), "status": runner.status()}


@router.post("/scene/enable")
async def enable_scene(req: Request, body: SceneEnableIn):
    _scene(req).set_enabled(body.enabled)
    return _scene(req).status()


@router.post("/music-mode")
async def set_music_mode(req: Request, body: SceneEnableIn):
    """Turn the active scene's music mode on/off (persisted with the scene).
    When on, playback crossfades the scene into fullscreen album art with the
    title and an optional waveform; it fades back when playback stops."""
    _scene(req).set_music_mode(body.enabled)
    return _scene(req).status()


class LevelsIn(BaseModel):
    bands: list[float] = Field(default_factory=list, max_length=64)


@router.post("/music/levels")
async def music_levels(body: LevelsIn):
    """Live audio levels from a browser (0..1 per band, a few times a second)
    for the music-mode waveform. Stale levels expire on their own."""
    return {"ok": True, "bands": record_levels(body.bands)}


@router.post("/scene/value")
async def push_scene_value(req: Request, body: SceneValueIn):
    _scene(req).push_value(body.name, body.value)
    return {"ok": True}


class SceneNameIn(BaseModel):
    name: str


@router.get("/scenes")
async def list_named_scenes(req: Request):
    from ..scene import list_scenes

    return {"scenes": list_scenes()}


@router.get("/fonts")
async def list_fonts(req: Request):
    """Available widget fonts (built-in + any dropped into app/scene/fonts/).
    Each entry's `height` lets the editor size the text box to the real, integer-
    scaled render height."""
    from ..scene import font_list

    return {"fonts": font_list()}


@router.post("/scenes/save")
async def save_named_scene(req: Request, body: SceneNameIn):
    from ..scene import save_named

    saved = save_named(body.name, _scene(req).scene)
    return {"ok": True, "name": saved}


@router.post("/scenes/load")
async def load_named_scene(req: Request, body: SceneNameIn):
    from ..scene import load_named

    scene = load_named(body.name)
    if scene is None:
        raise HTTPException(404, "scene not found")
    _scene(req).set_scene(scene)
    return {"scene": scene.to_json(), "status": _scene(req).status()}


@router.delete("/scenes/{name}")
async def delete_named_scene(req: Request, name: str):
    from ..scene import delete_named

    return {"ok": delete_named(name)}


@router.get("/scenes/{name}/preview")
async def named_scene_preview(req: Request, name: str):
    """A static PNG thumbnail of a saved scene, for the presets grid. Rendered
    on demand (always current) — the first frame of the scene's render."""
    from ..scene import load_named

    scene = load_named(name)
    if scene is None:
        raise HTTPException(404, "scene not found")
    img = _scene(req).render(scene, at_ms=0)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    resp = Response(content=buf.getvalue(), media_type="image/png")
    resp.headers["Cache-Control"] = "max-age=60"  # refreshes if a preset is re-saved
    return resp


@router.post("/scene/preview")
async def scene_preview(req: Request, body: dict, music: bool = False):
    """Render a (possibly unsaved) scene for the editor's live preview. Returns an
    animated GIF (playing the scene's animation loop natively in the browser) when
    anything animates, otherwise a static PNG. `music=1` forces the music-mode
    view so it can be designed without a track playing."""
    from ..scene import Scene

    runner = _scene(req)
    try:
        scene = Scene.from_json(body)
    except Exception as exc:
        raise HTTPException(400, f"invalid scene: {exc}")
    async with runner.preview_lock:  # one at a time, so quick edits answer in order
        t0 = time.perf_counter()
        frames = await runner.render_animation_live(scene, music_preview=music)
        resp = await asyncio.to_thread(_frames_response, frames)  # GIF encoding is slow too
    perf.preview.add((time.perf_counter() - t0) * 1000.0)
    resp.headers["Cache-Control"] = "no-store"
    return resp


class ScenePlanIn(BaseModel):
    scene: dict
    viewer: str = Field("", max_length=64)     # which editor this is
    selected: str | None = None                # the widget that's being edited
    music: bool = False                        # show the music view, whatever is playing
    size: tuple[int, int] | None = None        # of the picture it shows now
    has: list[str] = Field(default_factory=list, max_length=4096)  # parts it doesn't need again
    seen: str = ""                             # the last answer's `seen`


@router.post("/scene/plan")
async def scene_plan(req: Request, body: ScenePlanIn):
    """Describe a (possibly unsaved) scene for a browser that plays the preview itself
    (see scene/preview.py). 204 when nothing has changed since the last answer, 422 when
    it has to be /scene/preview instead."""
    from ..scene import Scene
    from ..scene.preview import CantPreview

    runner = _scene(req)
    try:
        scene = Scene.from_json(body.scene)
    except Exception as exc:
        raise HTTPException(400, f"invalid scene: {exc}")
    packed = "gzip" in req.headers.get("accept-encoding", "")
    t0 = time.perf_counter()
    try:
        message = await runner.previews.describe(
            scene, body.viewer, body.selected, music=body.music,
            size=body.size, has=body.has, seen=body.seen, compress=packed)
    except CantPreview:
        raise HTTPException(422, "this scene can't be previewed in the browser")
    perf.preview.add((time.perf_counter() - t0) * 1000.0)
    if message is None:
        return Response(status_code=204)
    headers = {"Cache-Control": "no-store", **({"Content-Encoding": "gzip"} if packed else {})}
    return Response(message, media_type="application/octet-stream", headers=headers)


# --- sprites (the assistant's sprite sheets) ---
class ClipIn(BaseModel):
    frames: list[int] = Field(default_factory=list)
    fps: float = Field(6.0, ge=0.5, le=60)
    loop: bool = True
    durations: list[int] = Field(default_factory=list)  # ms per frame; 0 = 1000 / fps
    flip: bool = False


class RegionIn(BaseModel):
    id: str | None = None
    sheet: str = ""
    name: str = ""
    x: int = Field(0, ge=0, le=8192)
    y: int = Field(0, ge=0, le=8192)
    w: int = Field(16, ge=1, le=8192)
    h: int = Field(16, ge=1, le=8192)
    cols: int = Field(1, ge=1, le=256)
    rows: int = Field(1, ge=1, le=256)
    gap_x: int = Field(0, ge=0, le=1024)
    gap_y: int = Field(0, ge=0, le=1024)
    order: str = "rows"  # rows | cols


class TriggerIn(BaseModel):
    id: str | None = None
    event: str
    clip: str = ""
    params: dict = Field(default_factory=dict)


class SheetNameIn(BaseModel):
    id: str
    name: str = ""


class SpriteUpdateIn(BaseModel):
    name: str | None = None
    sheets: list[SheetNameIn] | None = None
    transparent: str | None = None
    anchor: str | None = None
    idle_clip: str | None = None
    regions: list[RegionIn] | None = None
    clips: dict[str, ClipIn] | None = None
    triggers: list[TriggerIn] | None = None


class SpriteSayIn(BaseModel):
    text: str = ""
    clip: str = ""
    duration: float = Field(5.0, ge=0.5, le=120)
    widget_id: str | None = None


def _sprites(req: Request):
    return req.app.state.sprites


def _require_sprite(req: Request, sprite_id: str):
    sp = _sprites(req).get(sprite_id)
    if not sp:
        raise HTTPException(404, "sprite not found")
    return sp


@router.get("/sprites")
async def list_sprites(req: Request):
    from ..sprites import ANCHORS, PRESET_CLIPS, TRIGGER_EVENTS

    return {
        "sprites": [s.to_json(frames=False) for s in _sprites(req).list()],
        "presets": PRESET_CLIPS,
        "events": TRIGGER_EVENTS,
        "anchors": ANCHORS,
    }


@router.post("/sprites")
async def upload_sprite(req: Request, file: UploadFile = File(...), name: str | None = Form(None)):
    """Upload a sprite sheet. A first region is guessed (strip of squares /
    common tile size) and every frame becomes an "idle" clip; refine in the studio."""
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in {"png", "gif", "webp", "bmp"}:
        raise HTTPException(400, f"unsupported sheet type: .{ext} (use PNG with transparency)")
    data = await file.read()
    if len(data) > _MAX_UPLOAD:
        raise HTTPException(413, "file too large (max 25 MB)")
    try:
        sp = await asyncio.to_thread(_sprites(req).add, data, file.filename or f"sheet.{ext}", name)
    except Exception as exc:
        raise HTTPException(400, f"invalid image: {exc}")
    return sp.to_json()


@router.get("/sprites/{sprite_id}")
async def get_sprite(req: Request, sprite_id: str):
    return _require_sprite(req, sprite_id).to_json()


@router.put("/sprites/{sprite_id}")
async def update_sprite(req: Request, sprite_id: str, body: SpriteUpdateIn):
    patch = body.model_dump(exclude_unset=True)
    sp = _sprites(req).update(sprite_id, patch)
    if not sp:
        raise HTTPException(404, "sprite not found")
    return sp.to_json()


@router.delete("/sprites/{sprite_id}")
async def delete_sprite(req: Request, sprite_id: str):
    if not _sprites(req).delete(sprite_id):
        raise HTTPException(404, "sprite not found")
    return {"ok": True}


def _sheet_response(sp, sheet_id: str | None) -> Response:
    sh = sp.sheet(sheet_id)
    if sh is None or (sheet_id and sh.id != sheet_id):
        raise HTTPException(404, "sheet not found")
    mime = "image/gif" if sh.ext == "gif" else f"image/{sh.ext}"
    resp = Response((sp.dir / sh.file).read_bytes(), media_type=mime)
    # A sheet's file never changes once uploaded (a new upload gets a new id).
    resp.headers["Cache-Control"] = "max-age=31536000, immutable" if sheet_id else "max-age=3600"
    return resp


# Plain `def` routes run on a worker thread: these read and decode images, which
# must stay off the event loop that drives the panel.
@router.get("/sprites/{sprite_id}/sheet")
def sprite_sheet(req: Request, sprite_id: str):
    """The sprite's first sheet (older callers)."""
    return _sheet_response(_require_sprite(req, sprite_id), None)


@router.get("/sprites/{sprite_id}/sheets/{sheet_id}")
def sprite_sheet_by_id(req: Request, sprite_id: str, sheet_id: str):
    return _sheet_response(_require_sprite(req, sprite_id), sheet_id)


@router.post("/sprites/{sprite_id}/sheets")
async def sprite_add_sheet(req: Request, sprite_id: str, file: UploadFile = File(...), name: str | None = Form(None)):
    """Attach another sheet to a sprite (its frames get sliced in the studio)."""
    _require_sprite(req, sprite_id)
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in {"png", "gif", "webp", "bmp"}:
        raise HTTPException(400, f"unsupported sheet type: .{ext} (use PNG with transparency)")
    data = await file.read()
    if len(data) > _MAX_UPLOAD:
        raise HTTPException(413, "file too large (max 25 MB)")
    try:
        res = await asyncio.to_thread(_sprites(req).add_sheet, sprite_id, data, file.filename or f"sheet.{ext}", name)
    except Exception as exc:
        raise HTTPException(400, f"invalid image: {exc}")
    if not res:
        raise HTTPException(404, "sprite not found")
    sp, sheet = res
    out = sp.to_json()
    out["added_sheet"] = sheet.id
    return out


@router.delete("/sprites/{sprite_id}/sheets/{sheet_id}")
async def sprite_remove_sheet(req: Request, sprite_id: str, sheet_id: str):
    sp = _sprites(req).remove_sheet(sprite_id, sheet_id)
    if not sp:
        raise HTTPException(404, "sprite not found")
    return sp.to_json()


@router.get("/sprites/{sprite_id}/thumb")
def sprite_thumb(req: Request, sprite_id: str):
    """First frame of the idle clip, integer-scaled to ~96px, for the library."""
    from ..sprites import load_sheet

    sp = _require_sprite(req, sprite_id)
    _, clip = sp.clip_or_fallback(sp.idle_clip)
    idx = clip.frames[0] if clip.frames else 0
    sid, box = sp.frame_at(idx)
    sheet = load_sheet(sp, sid)
    cell = sheet.crop(box)
    if clip.flip:
        cell = cell.transpose(Image.FLIP_LEFT_RIGHT)
    scale = max(1, 96 // max(cell.width, cell.height))
    if scale > 1:
        cell = cell.resize((cell.width * scale, cell.height * scale), Image.NEAREST)
    buf = io.BytesIO()
    cell.save(buf, format="PNG")
    resp = Response(buf.getvalue(), media_type="image/png")
    resp.headers["Cache-Control"] = "max-age=3600"
    return resp


@router.get("/sprites/{sprite_id}/preview")
def sprite_clip_preview(req: Request, sprite_id: str, clip: str = "idle", scale: int = 2):
    """A clip as an animated GIF (over black, in the sprite's widget box) —
    previews in the UI."""
    from ..sprites import anchor_offset

    sp = _require_sprite(req, sprite_id)
    _, c = sp.clip_or_fallback(clip)
    scale = max(1, min(8, scale))
    frames = _scene(req)._sprite_renderer.frames(sp, scale, c.flip)
    if not frames:
        raise HTTPException(400, "sheet could not be rendered")
    bw, bh = sp.box
    bw, bh = bw * scale, bh * scale
    out = []
    for k, i in enumerate(c.frames or [0]):
        im = frames[max(0, min(len(frames) - 1, i))]
        bg = Image.new("RGB", (bw, bh), (0, 0, 0))
        bg.paste(im, anchor_offset(sp.anchor, bw, bh, im.width, im.height), im)
        out.append(Frame(bg, max(20, round(c.frame_ms(k)))))
    resp = _frames_response(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/sprite/say")
async def sprite_say(req: Request, body: SpriteSayIn):
    """Make the scene's sprite say something (speech bubble + a clip). Any
    external source can call this — a bot, Home Assistant, a script."""
    n = _scene(req).say(body.text, body.clip, body.duration, body.widget_id)
    return {"ok": True, "sprites": n}


# --- worlds (Tiled maps sprites live on as NPCs; docs/WORLDS.md) ---
_MAX_WORLD_ZIP = 10 * 1024 * 1024


def _worlds(req: Request):
    return req.app.state.worlds


def _require_world(req: Request, world_id: str):
    w = _worlds(req).get(world_id)
    if w is None:
        raise HTTPException(404, "world not found")
    return w


async def _add_world(req: Request, data: bytes, name: str | None):
    from ..world import WorldImportError

    try:
        w = await asyncio.to_thread(_worlds(req).add, data, name)  # parsing a big map is CPU work
    except WorldImportError as exc:
        raise HTTPException(400, str(exc))
    return w.to_json()


@router.get("/worlds")
async def list_worlds(req: Request):
    return {"worlds": [w.to_json() for w in _worlds(req).list()]}


@router.post("/worlds")
async def upload_world(req: Request, file: UploadFile = File(...), name: str | None = Form(None)):
    """Import a zipped Tiled project (JSON map + tilesets + PNGs)."""
    data = await file.read(_MAX_WORLD_ZIP + 1)
    if len(data) > _MAX_WORLD_ZIP:
        raise HTTPException(413, "zip too large (max 10 MB)")
    return await _add_world(req, data, name)


@router.post("/worlds/sample")
async def add_sample_world(req: Request, view: str = Form("topdown")):
    """A built-in demo map, so worlds can be tried without Tiled."""
    from ..world import sample_zip

    side = view == "side"
    return await _add_world(req, sample_zip("side" if side else "topdown"), "Sample (side view)" if side else "Sample (top-down)")


@router.post("/worlds/village")
async def add_starter_village(req: Request):
    """The starter village: a map, a helper and five neighbours with daily
    routines, saved as a scene ready to load. Asking again returns the one you
    already have (edits included) instead of making another."""
    from ..scene import list_scenes, load_named, save_named
    from ..world import VILLAGE_SCENE, create_village

    runner, worlds = _scene(req), _worlds(req)

    def build() -> tuple[str, bool]:
        names = list_scenes()
        for name in names:
            scene = load_named(name)
            if scene and any(w.type == "world" and w.config.get("template") == "village" and worlds.get(w.config.get("world_id"))
                             for w in scene.widgets):
                return name, False
        name, n = VILLAGE_SCENE, 2
        while name in names:  # never overwrite a scene of yours that has the name
            name, n = f"{VILLAGE_SCENE} {n}", n + 1
        scene = create_village(worlds, req.app.state.sprites, runner.content_size)
        return save_named(name, scene), True

    name, created = await asyncio.to_thread(build)
    return {"scene": name, "created": created}


@router.get("/worlds/{world_id}")
async def get_world(req: Request, world_id: str):
    w = _require_world(req, world_id)
    return {**w.to_json(), "spot_points": w.data["spots"], "spawn_points": w.data["spawns"]}


@router.delete("/worlds/{world_id}")
async def delete_world(req: Request, world_id: str):
    if not _worlds(req).delete(world_id):
        raise HTTPException(404, "world not found")
    return {"ok": True}


@router.get("/worlds/{world_id}/overview")
def world_overview(req: Request, world_id: str):
    """The whole map as a small PNG (sync handler → runs in the threadpool)."""
    from ..world.render import overview_png

    w = _require_world(req, world_id)
    return Response(overview_png(w, _scene(req)._world_renderer), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=31536000"})


class IdentifyIn(BaseModel):
    on: bool


@router.post("/matrix/identify")
async def matrix_identify(req: Request, body: IdentifyIn):
    """Show/hide the panel-identify pattern (numbers each physical panel) so a
    multi-panel layout can be configured."""
    _player(req).set_identify(body.on)
    return {"identifying": body.on}


@router.get("/update")
async def update_check(req: Request):
    """Current version + whether a newer one is available on the git remote."""
    return await asyncio.to_thread(updater.check)


@router.post("/update")
async def update_apply(req: Request):
    """Pull + apply the latest (smart update.sh, detached). The backend restarts
    itself if backend code changed, so the client should reconnect afterward."""
    try:
        return updater.run()
    except Exception as exc:
        raise HTTPException(400, str(exc))


@router.get("/perf")
async def perf_metrics(req: Request):
    """Live performance metrics — composite/preview timings, CPU%, load average.
    Watch this with a scene running to see the real load (on the Pi, load_avg is
    the key signal: 1.0 per fully-busy core, so ~4.0 saturates a Pi's 4 cores)."""
    snap = perf.snapshot()
    snap["matrix_backend"] = req.app.state.matrix.backend
    snap["engine"] = req.app.state.matrix.status()
    snap["scene_enabled"] = _scene(req).scene.enabled
    return snap


# --- overall status ---
@router.get("/status")
async def status(req: Request):
    matrix = req.app.state.matrix
    showing = _player(req).now_showing()
    return {
        # Signature so a browser scanning the LAN can recognise + name a Pi.
        "app": "pixel-pusher",
        "name": socket.gethostname(),
        "version": updater.current().get("version", "unknown"),
        "matrix": {
            "backend": matrix.backend,
            "engine": matrix.status(),
            "width": matrix.width,
            "height": matrix.height,
            "brightness": matrix.get_brightness(),
            "panels_wide": settings.matrix_panels_wide,
            "panels_tall": settings.matrix_panels_tall,
            "panel_cols": settings.matrix_panel_cols,
            "panel_rows": settings.matrix_panel_rows,
            "total_panels": settings.total_panels,
            "orientation": settings.matrix_orientation,
            "pwm_bits": settings.matrix_pwm_bits,
            "chain_length": settings.chain_length,
            "parallel": settings.parallel_chains,
            "identifying": _player(req).is_identifying(),
        },
        "power": power.estimate(settings.total_panels),
        "now_showing": {
            "source": showing.source,
            "label": showing.label,
            "media_id": showing.media_id,
            "animated": showing.animated,
            "frame_count": showing.frame_count,
        },
        "music": _poller(req).status(),
        "wled": _wled(req).status(),
        "scene": _scene(req).summary(),
    }
