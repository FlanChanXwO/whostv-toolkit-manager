import os
import shutil

BASE_URL = "https://whos.tv"
DATA_DIR = os.environ.get(
    "WHOSTV_DATA",
    os.path.join(os.path.expanduser("~"), ".whostv-toolkit"),
)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.environ.get("WHOSTV_DB", os.path.join(DATA_DIR, "accounts.db"))


def _migrate_legacy_db():
    """历史版本数据库可能散落在项目目录 / 包目录，迁移到统一数据目录。
    仅当目标库不存在时迁移，避免覆盖新数据。返回迁移来源路径或 None。"""
    if os.path.exists(DB_PATH):
        return None
    here = os.path.dirname(os.path.abspath(__file__))          # src/whostv_toolkit/
    src_dir = os.path.dirname(here)                            # src/
    project_root = os.path.dirname(src_dir)                    # 项目根
    candidates = [
        os.path.join(project_root, "accounts.db"),             # 项目根
        os.path.join(here, "accounts.db"),                     # 包目录
        os.path.join(here, "..", "accounts.db"),               # src/ 下
        os.path.join(os.path.expanduser("~"), "accounts.db"),  # 家目录
    ]
    for src in candidates:
        src = os.path.abspath(src)
        if os.path.isfile(src):
            try:
                shutil.copy2(src, DB_PATH)
                return src
            except Exception:
                continue
    return None


LEGACY_DB_MIGRATED_FROM = _migrate_legacy_db()

DEFAULT_ENGINE = os.environ.get("WHOSTV_ENGINE", "fingerprint")
DEFAULT_ENGINE_FALLBACK_FINGERPRINT = os.environ.get("WHOSTV_FINGERPRINT", "chrome136")

FINGERPRINTS = [
    "chrome136",
    "chrome131",
    "chrome124",
    "chrome120",
    "safari17_0",
    "firefox133",
    "chrome116",
    "chrome110",
]

API_LOGIN = "/api/login"
API_REGISTER = "/api/register"
API_PROFILE = "/api/user/profile"
API_SIGNIN = "/api/user/tasks/signin"
API_CAN_SEARCH = "/api/user/points/can-search"
API_RANDOM_TOP = "/api/search/random-top"
UPLOAD_SEARCH = "/upload-search"
SEARCH_RESULT = "/result"

INVITE_BASE = "https://whos.tv/invite/{}"
