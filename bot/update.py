"""Ставит обновление с GitHub или из скачанного kufar-bot*.zip. Код выхода 10: обновились, нужен перезапуск."""
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
GITHUB_ZIP = "https://codeload.github.com/Floud1k/kufar-bot/zip/refs/heads/main"
UPDATED = 10


def to_int(text: str) -> int:
    return int(text.strip()) if text.strip().isdigit() else 0


def prefix_of(names: list[str]) -> str:
    """Папка внутри архива: kufar-bot/ у моего, kufar-bot-main/ у скачанного с GitHub."""
    return next((n[: -len("bot/main.py")] for n in names
                 if n.startswith("kufar-bot") and n.count("/") == 2 and n.endswith("/bot/main.py")), "")


def zip_version(path: Path) -> int:
    """0, если это не архив бота."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            prefix = prefix_of(names)
            if not prefix or prefix + "VERSION" not in names:
                return 0
            return to_int(z.read(prefix + "VERSION").decode())
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError):
        return 0


def safe(name: str, prefix: str) -> bool:
    """Только файлы внутри папки бота, и никогда не токен, база и окружение."""
    if not name.startswith(prefix) or name.endswith("/") or "\\" in name or ":" in name:
        return False
    parts = PurePosixPath(name[len(prefix):]).parts
    return bool(parts) and ".." not in parts and parts[0] not in (".env", ".venv") and ".db" not in parts[-1]


def install(path: Path, root: Path) -> None:
    req = root / "requirements.txt"
    before = req.read_bytes() if req.exists() else b""
    with zipfile.ZipFile(path) as z:
        if z.testzip():
            raise zipfile.BadZipFile("архив повреждён")
        prefix = prefix_of(z.namelist())
        names = [n for n in z.namelist() if safe(n, prefix)]
        names.sort(key=lambda n: n == prefix + "VERSION")  # версию последней: оборвётся, поставим заново
        for name in names:
            target = root / name[len(prefix):]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
    if req.read_bytes() != before:
        (root / ".venv" / "ok").unlink(missing_ok=True)  # start.bat доставит новые библиотеки


def from_github(folder: Path) -> Path | None:
    """Скачивает свежую версию. Нет связи или репозиторий закрыт: обойдёмся без неё."""
    target = folder / "kufar-bot-github.zip"
    try:
        with urllib.request.urlopen(GITHUB_ZIP, timeout=20) as r:
            target.write_bytes(r.read())
        return target
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print("GitHub: репозиторий закрытый (Private), забрать обновление не могу")
        else:
            print(f"GitHub ответил ошибкой {e.code}")
    except OSError:
        print("GitHub недоступен, ищу обновление в «Загрузках»")
    return None


def run(root: Path, folders: list[Path]) -> int:
    version = root / "VERSION"
    current = to_int(version.read_text()) if version.exists() else 0
    found = [(zip_version(p), p) for f in folders if f.is_dir() for p in f.glob("kufar-bot*.zip")]
    new, path = max(found, key=lambda x: x[0], default=(0, None))
    if new <= current:
        print(f"Версия бота: {current}, новее нет")
        return 0
    install(path, root)
    print(f"Обновил бота: версия {current} -> {new} ({path.name})")
    return UPDATED


if __name__ == "__main__":
    try:
        with tempfile.TemporaryDirectory() as tmp:
            from_github(Path(tmp))
            code = run(ROOT, [Path(tmp), Path.home() / "Downloads", ROOT.parent, ROOT.parent.parent])
        sys.exit(code)
    except (OSError, zipfile.BadZipFile) as e:
        print(f"Не смог обновиться, запускаю текущую версию: {e}")
