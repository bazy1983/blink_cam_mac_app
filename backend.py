"""Local backend for Blink Desktop.

Runs an aiohttp server on 127.0.0.1 that wraps the unofficial `blinkpy`
library. The desktop window (see app.py) talks to it over HTTP. Every request
must carry a random per-launch token, so other local programs and web pages
cannot drive the camera through this server.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import shutil
import sys
import time
from pathlib import Path

import keyring
from aiohttp import ClientConnectorError, ClientSession, web
from blinkpy import api
from blinkpy.auth import Auth, BlinkTwoFARequiredError
from blinkpy.blinkpy import Blink

log = logging.getLogger("blink_desktop")

# In the packaged .app, bundled files live under sys._MEIPASS.
STATIC_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "static"
CACHE_DIR = Path.home() / "Library" / "Caches" / "BlinkDesktop"
CLIP_DIR = CACHE_DIR / "clips"
DOWNLOADS = Path.home() / "Downloads"
KEYCHAIN_SERVICE = "BlinkDesktop"
KEYCHAIN_ACCOUNT = "blink-login"


# --------------------------------------------------------------------------
# Credential storage (macOS Keychain)
# --------------------------------------------------------------------------

# A Keychain item can only be changed by the program that created it. The app is
# ad-hoc signed, so every rebuild (and the old Terminal version) counts as a different
# program. When the current item can't be updated, the login moves to a new item this
# build owns. A small non-secret pointer file records which item is current.
POINTER_FILE = Path.home() / "Library" / "Application Support" / "BlinkDesktop" / "keychain-item"


def _current_account() -> str:
    try:
        return POINTER_FILE.read_text().strip() or KEYCHAIN_ACCOUNT
    except OSError:
        return KEYCHAIN_ACCOUNT


def _switch_account() -> str:
    account = f"{KEYCHAIN_ACCOUNT}-{secrets.token_hex(4)}"
    POINTER_FILE.parent.mkdir(parents=True, exist_ok=True)
    POINTER_FILE.write_text(account)
    return account


def load_credentials() -> dict | None:
    raw = keyring.get_password(KEYCHAIN_SERVICE, _current_account())
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def save_credentials(data: dict) -> None:
    raw = json.dumps(data)
    try:
        keyring.set_password(KEYCHAIN_SERVICE, _current_account(), raw)
    except keyring.errors.PasswordSetError:
        log.info("Keychain item belongs to another build; moving login to a new item")
        keyring.set_password(KEYCHAIN_SERVICE, _switch_account(), raw)


def delete_credentials() -> None:
    try:
        keyring.delete_password(KEYCHAIN_SERVICE, _current_account())
    except keyring.errors.PasswordDeleteError:
        # Not ours to delete (or already gone): point at a fresh, empty item instead,
        # so the old login is no longer used.
        _switch_account()


# --------------------------------------------------------------------------
# Blink service
# --------------------------------------------------------------------------

class BlinkService:
    def __init__(self) -> None:
        self.session: ClientSession | None = None
        self.blink: Blink | None = None
        self.status = "starting"  # starting | logged_out | needs_2fa | ready
        self.error: str | None = None
        self.lock = asyncio.Lock()

    # ---- lifecycle -------------------------------------------------------

    async def _new_blink(self, login_data: dict) -> Blink:
        if self.session is None or self.session.closed:
            self.session = ClientSession()
        blink = Blink(session=self.session, refresh_rate=30)
        blink.auth = Auth(login_data, no_prompt=True, session=self.session,
                          callback=self._persist)
        return blink

    def _persist(self) -> None:
        if self.blink is not None:
            try:
                save_credentials(self.blink.auth.login_attributes)
            except Exception:  # noqa: BLE001
                log.exception("Could not save credentials to Keychain")

    async def resume(self) -> None:
        """Try to log in with tokens saved in the Keychain."""
        creds = load_credentials()
        if not creds:
            self.status = "logged_out"
            return
        try:
            self.blink = await self._new_blink(creds)
            ok = await self.blink.start()
        except BlinkTwoFARequiredError:
            self.status = "needs_2fa"
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Resume failed")
            ok = False
            self.error = str(exc)
        if ok:
            self.status = "ready"
            self._persist()
        else:
            self.status = "logged_out"
            self.error = "Saved session expired. Please sign in again."

    async def login(self, username: str, password: str) -> None:
        self.error = None
        self.blink = await self._new_blink({"username": username, "password": password})
        try:
            ok = await self.blink.start()
        except BlinkTwoFARequiredError:
            self.status = "needs_2fa"
            return
        if ok:
            self.status = "ready"
            self._persist()
        else:
            self.status = "logged_out"
            self.error = "Sign-in failed. Check your email and password."

    async def verify_2fa(self, code: str) -> None:
        self.error = None
        if self.blink is None:
            self.status = "logged_out"
            return
        ok = await self.blink.send_2fa_code(code)
        if ok:
            self.status = "ready"
            self._persist()
        else:
            self.error = "That code didn't work. Try again."

    async def logout(self) -> None:
        delete_credentials()
        self.blink = None
        self.status = "logged_out"
        self.error = None
        shutil.rmtree(CLIP_DIR, ignore_errors=True)

    async def close(self) -> None:
        if self.session and not self.session.closed:
            await self.session.close()

    # ---- helpers ---------------------------------------------------------

    def cameras(self):
        return list(self.blink.cameras.values()) if self.blink else []

    def camera(self, cam_id: str):
        for cam in self.cameras():
            if str(cam.camera_id) == cam_id:
                return cam
        raise web.HTTPNotFound(text="Unknown camera")

    async def refresh(self, force: bool = False) -> None:
        if self.blink is None:
            return
        async with self.lock:
            await self.blink.refresh(force=force)
        self._persist()

    async def wait_for_command(self, network_id, response, timeout=20) -> None:
        """Poll a Blink command until the camera reports it finished."""
        command_id = (response or {}).get("id")
        if not command_id:
            await asyncio.sleep(5)
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(1.5)
            status = await api.request_command_status(self.blink, network_id, command_id)
            if isinstance(status, dict) and status.get("complete"):
                return

    def media_url(self, path: str) -> str:
        # Only allow paths on the account's own Blink API host.
        if not path.startswith("/") or path.startswith("//") or "@" in path:
            raise web.HTTPBadRequest(text="Bad media path")
        return f"{self.blink.urls.base_url}{path}"

    async def fetch_bytes(self, url: str) -> bytes:
        resp = await api.http_get(self.blink, url=url, stream=True, json=False)
        if resp is None or resp.status != 200:
            raise web.HTTPBadGateway(text="Blink did not return the media")
        return await resp.read()


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------

# blinkpy can read/write night-vision settings only for these product types.
NIGHT_VISION_TYPES = {"owl", "catalina"}
# blinkpy's light command uses the Mini-family ("owls") endpoint, so it can't
# work for sync-module cameras (catalina) or doorbells (lotus).
NO_LIGHT_TYPES = {"catalina", "lotus", "doorbell"}


def camera_json(cam) -> dict:
    return {
        "light_capable": cam.product_type not in NO_LIGHT_TYPES,
        "light_on": cam.floodlight_enabled,
        "nv_capable": cam.product_type in NIGHT_VISION_TYPES,
        "id": str(cam.camera_id),
        "name": cam.name,
        "online": cam.online,
        "armed": bool(cam.motion_enabled),
        "motion": bool(cam.motion_detected),
        "battery": cam.battery,
        "temperature_c": cam.temperature_c,
        "wifi": cam.wifi_strength,
        "type": cam.product_type,
        "system": cam.sync.name,
        "last_record": cam.last_record,
        "has_thumbnail": bool(cam.thumbnail or cam.image_from_cache),
        "thumb_rev": hashlib.sha1((cam.thumbnail or "").encode()).hexdigest()[:10],
    }


def build_app(service: BlinkService, token: str) -> web.Application:
    routes = web.RouteTableDef()

    @web.middleware
    async def guard(request: web.Request, handler):
        if request.path.startswith("/api/"):
            supplied = request.headers.get("X-App-Token") or request.query.get("t", "")
            if not secrets.compare_digest(supplied, token):
                raise web.HTTPForbidden()
            needs_ready = request.path not in (
                "/api/state", "/api/login", "/api/2fa", "/api/logout")
            if needs_ready and service.status != "ready":
                raise web.HTTPConflict(text="Not signed in")
        return await handler(request)

    @routes.get("/")
    async def index(_):
        return web.FileResponse(STATIC_DIR / "index.html",
                                headers={"Cache-Control": "no-store"})

    # ---- auth ------------------------------------------------------------

    @routes.get("/api/state")
    async def state(_):
        return web.json_response({"status": service.status, "error": service.error})

    def auth_failure(exc: Exception, what: str) -> None:
        log.exception("%s failed", what)
        if isinstance(exc, (ClientConnectorError, asyncio.TimeoutError)):
            service.error = ("Couldn't reach Blink. Check the internet connection "
                             "and try again.")
        else:
            service.error = (f"{what} failed unexpectedly ({type(exc).__name__}). "
                             "Details are in ~/Library/Logs/BlinkDesktop.")

    @routes.post("/api/login")
    async def login(request):
        body = await request.json()
        try:
            await service.login(body.get("username", "").strip(), body.get("password", ""))
        except Exception as exc:  # noqa: BLE001
            service.status = "logged_out"
            auth_failure(exc, "Sign-in")
        return web.json_response({"status": service.status, "error": service.error})

    @routes.post("/api/2fa")
    async def twofa(request):
        body = await request.json()
        try:
            await service.verify_2fa(str(body.get("code", "")).strip())
        except Exception as exc:  # noqa: BLE001
            auth_failure(exc, "Verification")
        return web.json_response({"status": service.status, "error": service.error})

    @routes.post("/api/logout")
    async def logout(_):
        await service.logout()
        return web.json_response({"status": service.status})

    # ---- systems & cameras ----------------------------------------------

    @routes.get("/api/overview")
    async def overview(request):
        if request.query.get("refresh"):
            await service.refresh(force=request.query.get("refresh") == "force")
        systems = [{"name": name, "armed": bool(sync.arm), "online": sync.online}
                   for name, sync in service.blink.sync.items()]
        cams = sorted((camera_json(c) for c in service.cameras()),
                      key=lambda c: c["name"].lower())
        return web.json_response({"systems": systems, "cameras": cams})

    @routes.post("/api/systems/{name}/arm")
    async def arm_system(request):
        body = await request.json()
        sync = service.blink.sync.get(request.match_info["name"])
        if sync is None:
            raise web.HTTPNotFound(text="Unknown system")
        await sync.async_arm(bool(body.get("armed")))
        await asyncio.sleep(2)
        await service.refresh(force=True)
        return web.json_response({"ok": True})

    @routes.post("/api/cameras/{id}/motion")
    async def camera_motion(request):
        body = await request.json()
        cam = service.camera(request.match_info["id"])
        await cam.async_arm(bool(body.get("enabled")))
        await asyncio.sleep(2)
        await service.refresh(force=True)
        return web.json_response({"ok": True})

    @routes.post("/api/cameras/{id}/light")
    async def camera_light(request):
        body = await request.json()
        cam = service.camera(request.match_info["id"])
        async with service.lock:
            result = await cam.async_set_floodlight(bool(body.get("on")))
        if result is None:
            raise web.HTTPServiceUnavailable(
                text="The light didn't respond. The camera may be busy recording, "
                     "or this model may not have a light.")
        return web.json_response({"light_on": cam.floodlight_enabled})

    @routes.get("/api/cameras/{id}/night-vision")
    async def get_night_vision(request):
        cam = service.camera(request.match_info["id"])
        try:
            async with service.lock:
                info = await cam.night_vision
        except (KeyError, TypeError):
            info = None
        mode = (info or {}).get("illuminator_enable")
        return web.json_response({"mode": mode if mode in ("on", "off", "auto") else None})

    @routes.post("/api/cameras/{id}/night-vision")
    async def set_night_vision(request):
        body = await request.json()
        mode = body.get("mode")
        if mode not in ("on", "off", "auto"):
            raise web.HTTPBadRequest(text="Mode must be on, off or auto")
        cam = service.camera(request.match_info["id"])
        async with service.lock:
            result = await cam.async_set_night_vision(mode)
        if result is None:
            raise web.HTTPBadGateway(text="Blink didn't accept the night vision change.")
        return web.json_response({"mode": mode})

    @routes.get("/api/cameras/{id}/thumbnail")
    async def thumbnail(request):
        cam = service.camera(request.match_info["id"])
        data = cam.image_from_cache
        if data is None and cam.thumbnail:
            data = await service.fetch_bytes(cam.thumbnail)
        if not data:
            raise web.HTTPNotFound(text="No thumbnail yet")
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "no-store"})

    @routes.post("/api/cameras/{id}/snap")
    async def snap(request):
        cam = service.camera(request.match_info["id"])
        resp = await api.request_new_image(service.blink, cam.network_id,
                                           cam.camera_id, camera_type=cam.camera_type)
        await service.wait_for_command(cam.network_id, resp)
        await service.refresh(force=True)
        return web.json_response({"camera": camera_json(cam)})

    # ---- live view -------------------------------------------------------

    @routes.get("/api/cameras/{id}/live")
    async def live(request):
        cam = service.camera(request.match_info["id"])
        response = web.StreamResponse(headers={
            "Content-Type": "video/mp2t",
            "Cache-Control": "no-store",
        })
        await response.prepare(request)
        try:
            async with cam.liveview() as stream:
                async for chunk in stream.iter_mpegts():
                    await response.write(chunk)
        except (ConnectionResetError, asyncio.CancelledError):
            log.info("Live view for %s closed by viewer", cam.name)
        except NotImplementedError as exc:
            log.warning("Live view unsupported for %s: %s", cam.name, exc)
        except Exception:  # noqa: BLE001
            log.exception("Live view failed for %s", cam.name)
        return response

    # ---- clips -----------------------------------------------------------

    @routes.get("/api/clips")
    async def clips(request):
        days = max(1, min(int(request.query.get("days", "7")), 60))
        since = time.strftime("%Y/%m/%d %H:%M:%S",
                              time.localtime(time.time() - days * 86400))
        async with service.lock:
            media = await service.blink.get_videos_metadata(since=since, stop=4)
        items = [{
            "id": str(m.get("id")),
            "camera": m.get("device_name"),
            "created_at": m.get("created_at"),
            "source": m.get("source"),
            "media": m.get("media"),
            "thumbnail": m.get("thumbnail"),
            "watched": m.get("watched"),
        } for m in media if not m.get("deleted") and m.get("media")]
        items.sort(key=lambda m: m["created_at"] or "", reverse=True)
        return web.json_response({"clips": items})

    async def cached_clip(path: str) -> Path:
        CLIP_DIR.mkdir(parents=True, exist_ok=True)
        target = CLIP_DIR / (hashlib.sha256(path.encode()).hexdigest()[:32] + ".mp4")
        if not target.exists():
            data = await service.fetch_bytes(service.media_url(path))
            tmp = target.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.rename(target)
        return target

    @routes.get("/api/clip")
    async def clip(request):
        # FileResponse handles HTTP Range requests, which WebKit needs for MP4.
        return web.FileResponse(await cached_clip(request.query["path"]))

    @routes.get("/api/clip-thumb")
    async def clip_thumb(request):
        path = request.query["path"]
        if not path.endswith(".jpg") and "?" not in path:
            path += ".jpg"
        data = await service.fetch_bytes(service.media_url(path))
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=86400"})

    @routes.post("/api/clip/save")
    async def save_clip(request):
        body = await request.json()
        src = await cached_clip(body["path"])
        safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_"
                       for ch in f"{body.get('camera', 'blink')} {body.get('created_at', '')}")
        dest = DOWNLOADS / f"{safe.strip()[:80]}.mp4"
        n = 1
        while dest.exists():
            dest = dest.with_name(f"{safe.strip()[:80]} ({n}).mp4")
            n += 1
        shutil.copyfile(src, dest)
        return web.json_response({"saved_to": str(dest)})

    app = web.Application(middlewares=[guard])
    app.add_routes(routes)
    app.router.add_static("/static/", STATIC_DIR)
    return app
