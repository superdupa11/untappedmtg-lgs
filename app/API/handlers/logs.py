import functools
import logging
import os
from datetime import date
from termcolor import colored
from os import system

from API.handlers.config import APP_FILES_DIR, load_config

LOG_DIR = str(APP_FILES_DIR / "Logs")
LOG_LEVELS = {"debug": logging.DEBUG, "info": logging.INFO, "error": logging.ERROR}


class _DailyFileHandler(logging.FileHandler):
    """Appends to LOG_DIR/<today>.txt and moves on to a new file when the date changes, so a server
    that runs for days still writes each day's lines to that day's file. Unlike
    TimedRotatingFileHandler it never renames a file, which matters because the server, its reload
    worker and the cron jobs all append to the same day's file at once."""

    def __init__(self):
        self._day = date.today()
        super().__init__(self._path_for(self._day), mode="a", delay=True)

    @staticmethod
    def _path_for(day: date) -> str:
        return os.path.join(LOG_DIR, f"{day}.txt")

    def emit(self, record):
        # handle() holds the handler lock around emit(), so the switch can't race another thread.
        today = date.today()
        if today != self._day:
            self._day = today
            if self.stream is not None:
                self.stream.close()
                self.stream = None
            self.baseFilename = os.path.abspath(self._path_for(today))
        super().emit(record)


@functools.cache
def _configure() -> int:
    """Runs once per process, however many modules create a Logging() at import."""
    if os.name == "nt":
        system("color")  # turns on ANSI colors in the Windows console
    level = LOG_LEVELS[load_config('Server-Info').get('log_level', 'info')]
    os.makedirs(LOG_DIR, exist_ok=True)
    logging.basicConfig(level=level, handlers=[_DailyFileHandler()], format="%(asctime)s - %(levelname)s: %(message)s")
    return level


class Logging:
    def __init__(self):
        self.logging_level = _configure()

    def debug(self, message):
        if self.logging_level <= 10:
            print(f"[{colored('DEBUG', 'yellow')}] - {message}")
            logging.debug(message)

    def info(self, message):
        if self.logging_level <= 20:
            print(f"[{colored('INFO', 'green')}] - {message}")
            logging.info(message)

    def error(self, message):
        if self.logging_level <= 40:
            print(f"[{colored('ERROR', 'red')}] - {message}")
            logging.error(message)
