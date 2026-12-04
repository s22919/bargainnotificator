"""File locations and safe file writes.

Write to a temporary file first, then swap it in: closing the window mid-write leaves the old file instead of
a truncated one.

By default everything lives next to the code. In a container, BARGAIN_DATA_DIR points the bot's state files
(seen offers, price history, logs) to a persistent volume, and BARGAIN_CONFIG points to config.ini mounted
from a secret."""
import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).parent
DATA_DIR = Path(os.environ.get("BARGAIN_DATA_DIR") or BASE_DIR)
CONFIG_PATH = Path(os.environ.get("BARGAIN_CONFIG") or BASE_DIR / "config.ini")


def write_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)


def write_json(path: Path, data) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))


def read_json(path: Path, default):
    """Contents of a JSON file, or `default` when the file doesn't exist. A corrupted file is moved aside
    as <name>.zepsuty (and `default` is returned too), so the program can keep running."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        os.replace(path, path.with_name(path.name + ".zepsuty"))
        print(f"UWAGA: plik {path.name} był uszkodzony - odłożony jako {path.name}.zepsuty, zaczynam od nowa")
        return default
