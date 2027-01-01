import logging
import logging.handlers
import os
import platform
import sys
import urllib.error
import urllib.parse
import urllib.request

FULL_FORMAT = "%(asctime)s %(levelname)s: %(message)s"
SHORT_FORMAT = "%(levelname)s: %(message)s"

_version = "unknown version"


def set_version(version):
    global _version
    _version = version


class HTTPHandler(logging.Handler):

    _done = False

    def __init__(self, url):
        self._url = url
        logging.Handler.__init__(self)

    def emit(self, record):
        if self._done:
            return
        msg = f"exception with version={_version} platform={platform.platform()}:\n{record.exc_text}"
        params = urllib.parse.urlencode({"msg": msg})
        try:
            urllib.request.urlopen(f"{self._url}/logging_errors.php?{params}").read()
        except:
            pass
        self._done = True


class SecureFileHandler(logging.FileHandler):
    """
    Avoids an infinite loop creating a huge log file. It happens.
    Useful for a client who resets the log file.
    """

    _nb_records = 0
    _too_many_records = False

    def __init__(self, filename, mode="a", limit=1000000):
        self._records_limit = limit
        logging.FileHandler.__init__(self, filename, mode)

    def emit(self, record):
        if not self._too_many_records:
            self._nb_records += 1
            if self._nb_records <= self._records_limit:
                logging.FileHandler.emit(self, record)
            else:
                self._too_many_records = True
                if self.stream is not None:
                    self.stream.write("*** too many records, logging stopped ***\n")


class _NeverCrash:
    """
    Prevents crash with pythonw.exe (problems with stdout or stderr).
    """

    def __init__(self, f):
        self._f = f

    def __call__(self, *args, **kargs):
        try:
            self._f(*args, **kargs)
        except OSError:
            if "Errno 9" not in str(sys.exc_info()[1]):
                raise


def _configure_handler(h, format, level):
    h.setFormatter(logging.Formatter(format))
    logging.getLogger().addHandler(h)
    h.setLevel(level)


def add_secure_file_handler(
    name, mode, limit=1000000, level=logging.WARNING, format=FULL_FORMAT
):
    h = SecureFileHandler(name, mode, limit)
    _configure_handler(h, format, level)


def add_rotating_file_handler(
    name, mode, max_size, nb, level=logging.INFO, format=FULL_FORMAT
):
    h = logging.handlers.RotatingFileHandler(name, mode, max_size, nb)
    _configure_handler(h, format, level)


def add_http_handler(url, level=logging.ERROR, format=FULL_FORMAT):
    h = HTTPHandler(url)
    _configure_handler(h, format, level)


def add_console_handler(level=logging.INFO, format=SHORT_FORMAT):
    h = logging.StreamHandler(sys.stdout)
    _configure_handler(h, format, level)


def clear_handlers():
    root = logging.getLogger()
    for h in root.handlers[:]:
        root.removeHandler(h)
        h.close()


def _reraise_exception(*args, **kargs):
    raise


# Klango bridge patch: upstream's debug/info/warning/error/critical/
# exception go through the bare `logging` module functions, which log to
# the ROOT logger. Upstream's clientmain.main() then sets the ROOT
# logger's level to DEBUG and attaches file handlers to it directly -
# process-global, and would also affect Klango's own logging, not just
# SoundRTS's, so that part is still not vendored (see below).
#
# 2027-01-01: that meant NO handler was attached anywhere in this port,
# so every warning()/exception() call in the vendored engine code (server-
# side order errors included - see worldplayerbase.py's "problem with
# order: %s") was silently discarded - caught, logged nowhere, never seen.
# This is exactly the kind of bug that makes "the client says it sent the
# order but nothing happens" impossible to diagnose. Fixed by giving this
# module its OWN named logger ("soundrts") instead of using the bare
# logging.* functions (which imply the root logger) - a handler attached
# to this named logger captures everything logged through it without
# touching the root logger's handlers or level, so Klango's own logging is
# untouched either way; init_file_logging() below attaches a real file
# handler to it, call once from soundrts.py's run(app).
_logger = logging.getLogger("soundrts")
_logger.setLevel(logging.DEBUG)
_logger.propagate = False  # don't also hand records up to Klango's root logger

debug = _NeverCrash(_logger.debug)
info = _NeverCrash(_logger.info)
warning = _NeverCrash(_logger.warning)
error = _NeverCrash(_logger.error)
critical = _NeverCrash(_logger.critical)
if "pytest" in sys.modules:
    exception = _reraise_exception
else:
    exception = _NeverCrash(_logger.exception)


def init_file_logging(path, level=logging.DEBUG):
    """Attach a file handler to THIS program's own "soundrts" logger only
    (see module docstring) - safe to call every run(), idempotent (does
    nothing if a handler pointing at the same file is already attached)."""
    for h in _logger.handlers:
        if isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", None) == os.path.abspath(path):
            return
    h = SecureFileHandler(path, mode="a")
    h.setFormatter(logging.Formatter(FULL_FORMAT))
    h.setLevel(level)
    _logger.addHandler(h)
    _logger.info("--- logging started ---")
