import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path[:0] = [str(BACKEND), str(BACKEND / "src")]

from cytonn_weekly import env  # noqa: E402

from tests import conftest as _backend  # noqa: E402,F401  importing it refuses every non-loopback connection

# The app loads the repo's .env, which holds the real mail login; a test run once sent real invitations with it.
env.ENV_FILE = Path(__file__).with_name("no-env-file-in-tests")
