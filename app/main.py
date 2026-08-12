from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings
from app.database import Database
from app.integrations.jellyfin import JellyfinClient, JellyfinError
from app.integrations.qbittorrent import QBittorrentClient, QBittorrentError
from app.security import (
    RateLimiter,
    ensure_csrf_token,
    hash_password,
    request_identity,
    require_admin,
    validate_csrf,
    validate_password,
    verify_password,
)
from app.services import DownloadMonitor, SubmissionService
from app.torrent_metadata import TorrentValidationError, parse_magnet, parse_torrent_file


BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
logger = logging.getLogger(__name__)


def format_bytes(value: int | float | None) -> str:
    amount = float(value or 0)
    units = ["B", "KB", "MB", "GB", "TB"]
    for unit in units:
        if abs(amount) < 1024 or unit == units[-1]:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return "0 B"


def format_eta(value: int | None) -> str:
    seconds = int(value or 0)
    if seconds <= 0 or seconds >= 8_640_000:
        return "—"
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


templates.env.filters["filesize"] = format_bytes
templates.env.filters["eta"] = format_eta


def configure_logging(settings: Settings) -> None:
    root_logger = logging.getLogger()
    root_logger.setLevel(settings.log_level)
    if any(getattr(handler, "_torrent_inbox", False) for handler in root_logger.handlers):
        return
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        settings.log_path,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler._torrent_inbox = True  # type: ignore[attr-defined]
    root_logger.addHandler(file_handler)


class MagnetRequest(BaseModel):
    magnet_uri: str = Field(min_length=10, max_length=16_384)


def _flash(request: Request, message: str, category: str = "info") -> None:
    request.session["flash"] = {"message": message[:500], "category": category}


def _pop_flash(request: Request) -> dict[str, str] | None:
    return request.session.pop("flash", None)


def _html_context(request: Request, **values: Any) -> dict[str, Any]:
    context = {
        "request": request,
        "app_name": request.app.state.settings.name,
        "jellyfin_web_url": request.app.state.settings.jellyfin_web_url,
        "csrf_token": ensure_csrf_token(request),
        "authenticated": bool(request.session.get("authenticated")),
        "flash": _pop_flash(request),
    }
    context.update(values)
    return context


def _admin_redirect(request: Request) -> RedirectResponse | None:
    database: Database = request.app.state.database
    if not database.has_admin():
        return RedirectResponse("/setup", status_code=status.HTTP_303_SEE_OTHER)
    if not request.session.get("authenticated"):
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
    return None


async def _read_torrent_upload(upload: UploadFile, maximum: int) -> bytes:
    filename = upload.filename or ""
    if not filename.lower().endswith(".torrent"):
        raise TorrentValidationError("Upload must have a .torrent filename.")
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > maximum:
            raise TorrentValidationError("Torrent file exceeds the configured upload limit.")
        chunks.append(chunk)
    return b"".join(chunks)


def _public_submission(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "name": item["display_name"],
        "type": item["submission_type"],
        "state": item["state"],
        "progress": round(float(item["progress"]) * 100, 1),
        "download_speed": int(item["download_speed"]),
        "download_speed_display": f"{format_bytes(item['download_speed'])}/s",
        "amount_left": int(item["amount_left"]),
        "amount_left_display": format_bytes(item["amount_left"]),
        "eta": int(item["eta"]),
        "eta_display": format_eta(item["eta"]),
        "jellyfin_state": item["jellyfin_state"],
        "created_at": item["created_at"],
        "completed_at": item["completed_at"],
        "error": item["error_message"],
        "detail_url": f"/downloads/{item['id']}",
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings()
    session_secret = app_settings.prepare()
    configure_logging(app_settings)

    database = Database(app_settings.database_path)
    database.initialize()
    qbittorrent = QBittorrentClient(app_settings)
    jellyfin = JellyfinClient(app_settings)
    submissions = SubmissionService(app_settings, database, qbittorrent)
    monitor = DownloadMonitor(app_settings, database, qbittorrent, jellyfin)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task: asyncio.Task | None = None
        if app_settings.monitor_enabled:
            task = asyncio.create_task(monitor.run(), name="download-monitor")
        try:
            yield
        finally:
            monitor.stop()
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title=app_settings.name,
        docs_url="/api/docs" if app_settings.environment == "development" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = app_settings
    app.state.database = database
    app.state.qbittorrent = qbittorrent
    app.state.jellyfin = jellyfin
    app.state.submissions = submissions
    app.state.monitor = monitor
    app.state.rate_limiter = RateLimiter()

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        session_cookie="torrent_inbox_session",
        max_age=app_settings.session_max_age_seconds,
        same_site="strict",
        https_only=app_settings.secure_cookies,
    )
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        if request.url.path.startswith(("/login", "/setup", "/settings")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(404)
    async def not_found(request: Request, _: HTTPException):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_html_context(request, title="Not found", message="That page does not exist."),
            status_code=404,
        )

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_page(request: Request):
        if database.has_admin():
            return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request=request,
            name="setup.html",
            context=_html_context(request, title="Create administrator"),
        )

    @app.post("/setup")
    async def setup_admin(
        request: Request,
        password: Annotated[str, Form()],
        confirm_password: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ):
        if database.has_admin():
            raise HTTPException(status_code=409, detail="Administrator is already configured")
        validate_csrf(request, csrf_token)
        app.state.rate_limiter.check(
            f"setup:{request_identity(request)}", limit=5, window_seconds=300
        )
        if password != confirm_password:
            _flash(request, "Passwords do not match.", "error")
            return RedirectResponse("/setup", status_code=status.HTTP_303_SEE_OTHER)
        try:
            stored_hash = hash_password(password)
        except ValueError as exc:
            _flash(request, str(exc), "error")
            return RedirectResponse("/setup", status_code=status.HTTP_303_SEE_OTHER)
        database.set_setting("admin_password_hash", stored_hash)
        request.session.clear()
        request.session["authenticated"] = True
        ensure_csrf_token(request)
        _flash(request, "Administrator created. Configure the integrations before submitting.", "success")
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if not database.has_admin():
            return RedirectResponse("/setup", status_code=status.HTTP_303_SEE_OTHER)
        if request.session.get("authenticated"):
            return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context=_html_context(request, title="Sign in"),
        )

    @app.post("/login")
    async def login(
        request: Request,
        password: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ):
        validate_csrf(request, csrf_token)
        identity = request_identity(request)
        app.state.rate_limiter.check(f"login:{identity}", limit=5, window_seconds=300)
        stored_hash = database.get_setting("admin_password_hash")
        if not stored_hash or not verify_password(password, stored_hash):
            _flash(request, "Incorrect password.", "error")
            return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
        request.session.clear()
        request.session["authenticated"] = True
        ensure_csrf_token(request)
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)

    @app.post("/logout")
    async def logout(request: Request, csrf_token: Annotated[str, Form()]):
        require_admin(request)
        validate_csrf(request, csrf_token)
        request.session.clear()
        return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        redirect = _admin_redirect(request)
        if redirect:
            return redirect
        items = database.list_submissions(limit=100)
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context=_html_context(
                request,
                title="Downloads",
                submissions=items,
                upload_limit=format_bytes(app_settings.upload_max_bytes),
                qbittorrent_configured=app_settings.qbittorrent_configured,
            ),
        )

    @app.post("/submit/magnet")
    async def submit_magnet_form(
        request: Request,
        magnet_uri: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ):
        require_admin(request)
        validate_csrf(request, csrf_token)
        app.state.rate_limiter.check(
            f"submit:{request_identity(request)}", limit=20, window_seconds=60
        )
        try:
            metadata = parse_magnet(magnet_uri)
            submission, created = await submissions.submit_magnet(magnet_uri.strip(), metadata)
        except (TorrentValidationError, QBittorrentError) as exc:
            _flash(request, str(exc), "error")
            return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
        if created:
            _flash(request, f"Added {submission['display_name']} to qBittorrent.", "success")
        else:
            _flash(request, "That torrent has already been submitted.", "info")
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)

    @app.post("/submit/torrent")
    async def submit_torrent_form(
        request: Request,
        torrent_file: Annotated[UploadFile, File()],
        csrf_token: Annotated[str, Form()],
    ):
        require_admin(request)
        validate_csrf(request, csrf_token)
        app.state.rate_limiter.check(
            f"submit:{request_identity(request)}", limit=20, window_seconds=60
        )
        try:
            payload = await _read_torrent_upload(torrent_file, app_settings.upload_max_bytes)
            metadata = parse_torrent_file(payload)
            submission, created = await submissions.submit_torrent(
                torrent_file.filename or "upload.torrent", payload, metadata
            )
        except (TorrentValidationError, QBittorrentError) as exc:
            _flash(request, str(exc), "error")
            return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
        finally:
            await torrent_file.close()
        if created:
            _flash(request, f"Added {submission['display_name']} to qBittorrent.", "success")
        else:
            _flash(request, "That torrent has already been submitted.", "info")
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)

    @app.get("/downloads/{submission_id}", response_class=HTMLResponse)
    async def download_detail(request: Request, submission_id: str):
        redirect = _admin_redirect(request)
        if redirect:
            return redirect
        item = database.get_submission(submission_id)
        if not item:
            raise HTTPException(status_code=404)
        return templates.TemplateResponse(
            request=request,
            name="detail.html",
            context=_html_context(request, title=item["display_name"], submission=item),
        )

    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        redirect = _admin_redirect(request)
        if redirect:
            return redirect
        safe_settings = {
            "qBittorrent URL": app_settings.qbittorrent_url,
            "qBittorrent user": app_settings.qbittorrent_username,
            "qBittorrent authentication": "API key"
            if app_settings.qbittorrent_api_key.get_secret_value()
            else "Username and password",
            "qBittorrent category": app_settings.qbittorrent_category,
            "Final media root": str(app_settings.final_media_root),
            "Jellyfin URL": app_settings.jellyfin_url,
            "Polling interval": f"{app_settings.poll_interval_seconds} seconds",
            "Upload limit": format_bytes(app_settings.upload_max_bytes),
            "Secure cookies": "Enabled" if app_settings.secure_cookies else "Disabled",
        }
        return templates.TemplateResponse(
            request=request,
            name="settings.html",
            context=_html_context(
                request,
                title="Settings",
                settings=safe_settings,
                qbittorrent_configured=app_settings.qbittorrent_configured,
                jellyfin_configured=app_settings.jellyfin_configured,
            ),
        )

    async def health_snapshot() -> dict[str, Any]:
        qbit: dict[str, Any] = {"state": "not_configured"}
        jelly: dict[str, Any] = {"state": "not_configured"}

        async def check_qbit():
            if not app_settings.qbittorrent_configured:
                return
            try:
                version = await qbittorrent.version()
                qbit.update(state="ok", detail=f"qBittorrent {version}")
            except QBittorrentError as exc:
                qbit.update(state="error", detail=str(exc))

        async def check_jellyfin():
            if not app_settings.jellyfin_configured:
                return
            try:
                info = await jellyfin.system_info()
                version = str(info.get("Version", "unknown"))
                jelly.update(state="ok", detail=f"Jellyfin {version}")
            except JellyfinError as exc:
                jelly.update(state="error", detail=str(exc))

        await asyncio.gather(check_qbit(), check_jellyfin())
        media_exists = app_settings.final_media_root.is_dir()
        return {
            "application": {"state": "ok", "detail": "Application and database are available."},
            "qbittorrent": qbit,
            "jellyfin": jelly,
            "media_path": {
                "state": "ok" if media_exists else "error",
                "detail": str(app_settings.final_media_root)
                if media_exists
                else "Configured final media folder does not exist.",
            },
        }

    @app.get("/health", response_class=HTMLResponse)
    async def health_page(request: Request):
        redirect = _admin_redirect(request)
        if redirect:
            return redirect
        health = await health_snapshot()
        return templates.TemplateResponse(
            request=request,
            name="health.html",
            context=_html_context(request, title="System health", health=health),
        )

    @app.get("/api/health")
    async def api_health(request: Request):
        require_admin(request)
        return await health_snapshot()

    @app.get("/api/downloads")
    async def api_downloads(request: Request):
        require_admin(request)
        return {"downloads": [_public_submission(item) for item in database.list_submissions(limit=100)]}

    @app.get("/api/downloads/{submission_id}")
    async def api_download(request: Request, submission_id: str):
        require_admin(request)
        item = database.get_submission(submission_id)
        if not item:
            raise HTTPException(status_code=404, detail="Download not found")
        return _public_submission(item)

    @app.post("/api/submissions/magnet", status_code=status.HTTP_202_ACCEPTED)
    async def api_submit_magnet(
        request: Request,
        body: MagnetRequest,
        x_csrf_token: Annotated[str | None, Header()] = None,
    ):
        require_admin(request)
        validate_csrf(request, x_csrf_token)
        app.state.rate_limiter.check(
            f"submit:{request_identity(request)}", limit=20, window_seconds=60
        )
        try:
            metadata = parse_magnet(body.magnet_uri)
            item, created = await submissions.submit_magnet(body.magnet_uri.strip(), metadata)
        except TorrentValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except QBittorrentError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"created": created, "download": _public_submission(item)}

    @app.post("/api/submissions/torrent", status_code=status.HTTP_202_ACCEPTED)
    async def api_submit_torrent(
        request: Request,
        torrent_file: Annotated[UploadFile, File()],
        x_csrf_token: Annotated[str | None, Header()] = None,
    ):
        require_admin(request)
        validate_csrf(request, x_csrf_token)
        app.state.rate_limiter.check(
            f"submit:{request_identity(request)}", limit=20, window_seconds=60
        )
        try:
            payload = await _read_torrent_upload(torrent_file, app_settings.upload_max_bytes)
            metadata = parse_torrent_file(payload)
            item, created = await submissions.submit_torrent(
                torrent_file.filename or "upload.torrent", payload, metadata
            )
        except TorrentValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except QBittorrentError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        finally:
            await torrent_file.close()
        return {"created": created, "download": _public_submission(item)}

    @app.post("/api/integrations/test/qbittorrent")
    async def test_qbittorrent(
        request: Request,
        x_csrf_token: Annotated[str | None, Header()] = None,
    ):
        require_admin(request)
        validate_csrf(request, x_csrf_token)
        try:
            version = await qbittorrent.version()
        except QBittorrentError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"ok": True, "message": f"Connected to qBittorrent {version}."}

    @app.post("/api/integrations/test/jellyfin")
    async def test_jellyfin(
        request: Request,
        x_csrf_token: Annotated[str | None, Header()] = None,
    ):
        require_admin(request)
        validate_csrf(request, x_csrf_token)
        try:
            info = await jellyfin.system_info()
        except JellyfinError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"ok": True, "message": f"Connected to Jellyfin {info.get('Version', 'unknown')}."}

    return app
