"""ElliNetIRCd, an asynchronous IRC server built on trio."""

import logging
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("ellinetircd")
except PackageNotFoundError:
    __version__ = "unknown"

# Two log levels on top of the standard ones: raw traffic, and things worth an administrator's attention
IO = logging.INFO - 5
SECURITY = logging.ERROR + 5
logging.addLevelName(IO, "IO")
logging.addLevelName(SECURITY, "SECURITY")

logger = logging.getLogger(__name__)
