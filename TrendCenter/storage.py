"""Where Noize keeps files that should survive a redeploy.

Railway wipes the container's disk on every deploy. If a Railway volume is
attached to the service, Railway sets RAILWAY_VOLUME_MOUNT_PATH and everything
here lives on the volume: the daily case-file drop, its narrations, the
no-repeat story history and the Nightly Broadcast episodes. Without a volume
(or locally) it falls back to the app folder, which is where these files lived
before, so nothing moves on a local machine.
"""
import os

_APP_DIR = os.path.dirname(os.path.abspath(__file__))

DATA_DIR = (os.getenv("NOIZE_DATA_DIR")
            or os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
            or _APP_DIR)
os.makedirs(DATA_DIR, exist_ok=True)


def data_path(*parts):
    """Absolute path inside the persistent data folder."""
    return os.path.join(DATA_DIR, *parts)
