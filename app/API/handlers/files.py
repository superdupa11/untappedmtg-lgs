import os
import shutil
import time


def atomic_write(path, data: bytes) -> None:
    """Writes data to a per-call tmp file beside path, then os.replace()s it into place, so a
    reader (or a crash mid-write) never sees a half-written file and concurrent writers can't
    interleave into a corrupt one; last writer just wins. Keeps an existing file's permission bits.
    Synchronous file I/O: call it through asyncio.to_thread from async code."""
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp-{os.getpid()}-{time.monotonic_ns()}"
    try:
        with open(tmp_path, "wb") as f:
            f.write(data)
        try:
            shutil.copymode(path, tmp_path)
        except FileNotFoundError:
            pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except FileNotFoundError:
            pass
        raise
