import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Config:
    token: str
    db_path: Path
    owner_ids: frozenset[int]
    call_words: tuple[str, ...]
    name: str = "Zero - Chat"


def load_config() -> Config:
    _read_env_file(ROOT / ".env")

    token = os.environ.get("BOT_TOKEN", "")
    if not token:
        raise SystemExit("Не задан BOT_TOKEN. Скопируйте .env.example в .env и впишите токен.")

    db_path = Path(os.environ.get("DB_PATH", "data/zero.db"))
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)

    owners = frozenset(int(x) for x in os.environ.get("OWNER_IDS", "").replace(" ", "").split(",") if x.isdigit())
    words = tuple(w.strip().lower() for w in os.environ.get("CALL_WORDS", "зеро,zero").split(",") if w.strip())
    return Config(token=token, db_path=db_path, owner_ids=owners, call_words=words)
