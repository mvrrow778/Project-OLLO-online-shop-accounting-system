from __future__ import annotations

import os
import re
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ZERDE_DIR = Path("/Users/demyan/Downloads/zerde")


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_env_file(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SHOP_DB = Path(os.getenv("ZERDE_DB_PATH", str(DEFAULT_ZERDE_DIR / "db.sqlite3")))
MEDIA_ROOT = Path(os.getenv("ZERDE_MEDIA_ROOT", str(DEFAULT_ZERDE_DIR / "media")))
BOT_DB = Path(os.getenv("BOT_DB_PATH", str(BASE_DIR / "bot.sqlite3")))
SUPERUSER_IDS = {
    int(item)
    for item in re.split(r"[,\s]+", os.getenv("SUPERUSER_IDS", "1208955265,1375450619").strip())
    if item
}

PRODUCTS_PER_PAGE = 6
LOW_STOCK_LIMIT = 5
