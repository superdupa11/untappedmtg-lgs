import uvicorn
from API.handlers.logs import Logging
from API.handlers import config as cf


async def app(scope, receive, send):
    ...


if __name__ == "__main__":
    logger = Logging()
    logger.info("Starting Uvicorn")
    config = cf.load_config('Server-Info')
    uvicorn.run(
        app="API.routers.api:app",
        port=config.get('port', 8080),
        host=config.get('host', '127.0.0.1'),
        reload=config.get('uvicorn_reload', False),
        reload_includes=["*.py"],
        reload_excludes=["App_Files/*"],
        # The largest message a shared game's host can send (API/routers/shared_games.py). uvicorn's
        # own limit is 16 MB.
        ws_max_size=1024 * 1024,
        # forwarded_allow_ips="*",
        # proxy_headers=True,
        # timeout_graceful_shutdown=10,
        )