from pathlib import Path
from fastapi import FastAPI, APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.docs import get_swagger_ui_html
from contextlib import asynccontextmanager
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
import asyncio
import secrets
import traceback
from API.routers import auth, backups, games, game_turns, players, decks, death_messages, archidekt, game_formats, game_layouts, scryfall, device_auth, elimination_methods, damage_types, admin, central_drafts, tournaments, roles, shared_games
from API.handlers.logs import Logging
from API.handlers.rate_limit import limiter
import API.handlers.accounts as accounts
import API.handlers.config as cf
import API.handlers.secret_check as secret_check
import API.handlers.sql_handler as sql
import API.handlers.scryfall_bulk as scryfall_bulk
from API.classes.c_auth import get_current_active_user, RETURNING_COOKIE, WebAuthRequired
from Web.routers import home


VERSION = "1.1.0"
DESCRIPTION = """<a href="https://github.com/superdupa11/untappedmtg-lgs" target="_blank">Github Project</a> \n\nClick here to go back to <a href=/home>home</a>"""
SUMMARY = "Fun development project to track status for MTG Commander games with my friends!"

_WEB_DIR = Path(__file__).parents[2] / "Web"
_TEMPLATES_DIR = _WEB_DIR / "templates" / "macros"
# Read once at import time — main.py's reload_includes only watches *.py, so editing
# docs_nav.html alone will NOT hot-reload; restart the server (or touch a .py file) to pick it up.
_NAV_HTML = (_TEMPLATES_DIR / "docs_nav.html").read_text()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Before anything else, so a store never serves a page with a forgeable session key
    # (Tududi 476). Raising here makes uvicorn exit with "Application startup failed".
    problems = secret_check.startup_problems(cf.load_config('Server-Info'), cf.load_config('SQL-Info'))
    if problems:
        for problem in problems:
            logger.error(f"Refusing to start: {problem}")
        raise RuntimeError("Refusing to start: " + " ".join(problems))
    await sql.init_pool()
    try:
        await accounts.register_mode()  # prints the setup code if nobody has an account yet
    except Exception as exc:
        logger.error(f"Couldn't check for accounts: {exc}")
    if not scryfall_bulk.bulk_data_file_exists():
        logger.info("Scryfall bulk data file missing — starting background download")
        asyncio.create_task(scryfall_bulk.refresh_bulk_data())
    yield
    await sql.close_pool()



# Global Config
app = FastAPI(version=VERSION, title="API Docs", description=DESCRIPTION, summary=SUMMARY, docs_url=None, lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
router = APIRouter()

# No inline script runs (Tududi 434): every page's script is a file under /static (pages/ holds the
# ones each template loads), values a script needs from the server come in a
# <script type="application/json"> block, and markup names its handlers in data-on-* attributes that
# static/actions.js dispatches. The one exception is /docs, where FastAPI writes Swagger UI's setup
# inline; security_headers gives that page a nonce for it. Styles still allow 'unsafe-inline' (style=
# attributes throughout). Fonts (Cinzel/JetBrains
# Mono/Inter) are vendored under /static/fonts (see /static/fonts.css) rather than pulled from
# Google Fonts, so style-src/font-src need only 'self'. connect-src includes Scryfall's live API
# directly since deck_edit.html / decks_create.html fetch card-search/prints data client-side
# before a card is saved; card-art itself is always served through this app's own
# /api/scryfall-cache/image proxy (get_cached_image() in routers/scryfall.py) rather than
# hotlinked from Scryfall's image CDN, so img-src needs no third-party allowance at all. No
# CORSMiddleware: this app only ever serves its own templates/API from one origin. HSTS is
# intentionally NOT set here — enforce it at the reverse proxy (Nginx Proxy Manager) layer once
# TLS exists, since sending it over plain HTTP would tell browsers to force HTTPS on a domain
# that doesn't have a cert yet.
_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self' https://api.scryfall.com; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self';"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    docs = request.url.path == "/docs"
    if docs:
        # custom_docs puts it on Swagger UI's inline setup script.
        request.state.csp_nonce = secrets.token_urlsafe(16)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if docs:
        # admin_docs.html embeds this page in a same-origin iframe (Admin → API Docs) — 'none'/DENY
        # blocked that embed outright, so relax to same-origin here only.
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = (
            _CSP.replace("frame-ancestors 'none';", "frame-ancestors 'self';")
            .replace("script-src 'self'", f"script-src 'self' 'nonce-{request.state.csp_nonce}'"))
    else:
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = _CSP
    return response


@app.exception_handler(WebAuthRequired)
async def web_auth_required(request: Request, exc: WebAuthRequired):
    """Every Web page embeds real data server-side, so there's no auth-free page to redirect
    an unauthenticated visitor to — render sign-in-required.html in place instead (still status
    401 so it isn't mistaken for a normal 200 response by anything scraping/monitoring the site).
    On a site nobody has an account on yet, there's nothing to sign in to, so it's off to set it up.
    /home is the front door (index below), so it does more: Register for someone new, and the
    sign-in dialog already open for someone who has signed in on this browser before."""
    front_door = request.url.path == "/home"
    if await accounts.setup_needed() or (front_door and RETURNING_COOKIE not in request.cookies):
        return RedirectResponse("/register")
    return home.templates.TemplateResponse(
        request, "sign_in_required.html", {"admin_required": exc.admin_required, "open_login": front_door}, status_code=401)


@app.exception_handler(Exception)
async def log_unhandled_exceptions(request: Request, exc: Exception):
    """Starlette's default handler for uncaught exceptions only prints to stderr, which isn't
    captured by the app's own Logging class/log file — so unhandled errors (e.g. a bad DB
    connection, a bug deep in a route) were invisible outside `docker logs`. Log them here too
    so they show up in App_Files/Logs/{date}.txt alongside everything else."""
    logger.error(f"Unhandled exception on {request.method} {request.url.path}: {exc}\n{traceback.format_exc()}")
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})


def _sub(html: str, needle: str, replacement: str) -> str:
    """Like str.replace(needle, replacement, 1), but logs instead of silently no-op'ing when
    needle isn't found — e.g. because an unpinned FastAPI upgrade changed get_swagger_ui_html()'s
    markup out from under us. Returns html unchanged on a miss so /docs still renders, just
    without that one injection, rather than 500ing for every visitor."""
    if needle not in html:
        logger.error(f"custom_docs: injection point not found, skipping: {needle!r}")
        return html
    return html.replace(needle, replacement, 1)


@router.get("/docs", include_in_schema=False)
async def custom_docs(request: Request, embed: bool = False):
    html_response = get_swagger_ui_html(
        openapi_url=str(request.app.url_path_for("openapi")),
        title=request.app.title + " - Swagger UI",
        # Self-hosted (was the jsdelivr CDN default) — an ad blocker, firewall, or CDN hiccup
        # blocking that request left this page rendering nothing but the nav, since Swagger UI's
        # own markup is entirely built by this bundle at runtime with no server-side fallback.
        swagger_js_url="/static/swagger-ui-bundle.js?version=5.32.15",
        swagger_css_url="/static/swagger_dark_base.min.css",
        swagger_favicon_url="/favicon.ico",
        # Sort sections (tags) and the endpoints within each A–Z in the UI only; the OpenAPI
        # schema keeps router-registration order.
        swagger_ui_parameters={"tagsSorter": "alpha", "operationsSorter": "alpha"},
    )
    html = html_response.body.decode()

    # get_swagger_ui_html() has included a viewport meta tag in some versions but not others —
    # only add one if it's missing, so an upstream change can't leave us with two.
    head_extras = []
    if 'name="viewport"' not in html:
        head_extras.append('<meta name="viewport" content="width=device-width, initial-scale=1.0">')
    if "<meta charset" not in html:
        head_extras.append('<meta charset="UTF-8">')
    if head_extras:
        html = _sub(html, "<head>", "<head>\n    " + "\n    ".join(head_extras))

    html = _sub(
        html,
        '<link type="text/css" rel="stylesheet" href="/static/swagger_dark_base.min.css">',
        # Same content-hash cache-bust as layout.html (home.asset_version), so this page never
        # ends up styled by a stale cached copy while every other page updates.
        f'<link type="text/css" rel="stylesheet" href="/static/elderspell.css?version={home.asset_version("elderspell.css")}">\n    '
        '<link type="text/css" rel="stylesheet" href="/static/swagger_dark_base.min.css">\n    '
        f'<link type="text/css" rel="stylesheet" href="/static/swagger_elderspell.css?version={home.asset_version("swagger_elderspell.css")}">',
    )
    html = _sub(html, "<body>\n", f"<body>\n{_NAV_HTML}\n")
    html = _sub(
        html,
        '"layout": "BaseLayout",',
        '"layout": "BaseLayout",\n    requestInterceptor: (req) => { const t = localStorage.getItem("authToken"); if (t) req.headers["Authorization"] = "Bearer " + t; return req; },',
    )
    # Swagger UI's setup is an inline script, allowed by this request's nonce (security_headers).
    html = _sub(html, "<script>", f'<script nonce="{request.state.csp_nonce}">')
    html = _sub(html, "</body>", "".join(
        f'<script src="/static/{name}?version={home.asset_version(name)}"></script>\n'
        for name in ("actions.js", "docs_nav.js")) + "</body>")
    if embed:
        html = _sub(
            html,
            "</head>",
            "<style>.nav,.mobile-nav,.toast-container{display:none!important;}</style></head>",
        )
    return HTMLResponse(html)


app.include_router(router)
app.include_router(auth.router)
app.include_router(device_auth.router)
app.include_router(archidekt.router)
app.include_router(death_messages.router)
app.include_router(decks.public_router)
app.include_router(decks.router)
app.include_router(games.router)
app.include_router(game_turns.router)
app.include_router(shared_games.router)
app.include_router(game_formats.router)
app.include_router(game_layouts.router)
app.include_router(elimination_methods.router)
app.include_router(damage_types.router)
app.include_router(players.router)
app.include_router(scryfall.router)
app.include_router(scryfall.public_router)
app.include_router(roles.router)
app.include_router(admin.router)
app.include_router(backups.router)
app.include_router(central_drafts.router)
app.include_router(tournaments.router)
app.include_router(home.public_router)
app.include_router(home.router)
app.include_router(home.guest_router)
app.mount("/static", StaticFiles(directory=_WEB_DIR / "static"), name="static")
logger = Logging()


# FASTAPI GET base website info
@app.get("/", response_class=RedirectResponse)
async def index():
    logger.info("/")
    return RedirectResponse("/home")


@app.get("/health", include_in_schema=False)
async def health():
    """The Docker HEALTHCHECK's (Tududi 477, as Central's 167): 503 unless the database answers
    within 3 seconds. Not asyncio.wait_for, which waits for the cancelled query to clean up: on a
    dead network that takes longer than the HEALTHCHECK's own timeout. Logs only failures, since
    it's hit every 30 seconds."""
    check = asyncio.create_task(sql.select("SELECT 1"))
    check.add_done_callback(lambda task: task.cancelled() or task.exception())
    done, _ = await asyncio.wait({check}, timeout=3)
    if not done:
        check.cancel()
    error = check.exception() if done else "no answer in 3 seconds"
    if error:
        logger.error(f"/health: database check failed: {error!r}")
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}


@app.get("/favicon.ico")
async def favicon():
    logger.info("/favicon.ico")
    return FileResponse(_WEB_DIR / "static" / "favicon.ico")


@app.get("/sw.js")
async def service_worker():
    # Served from root (not /static) so the default registration scope covers the whole
    # site — a service worker registered from under /static would only ever control /static/*.
    return FileResponse(_WEB_DIR / "static" / "sw.js", media_type="application/javascript")
