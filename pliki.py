"""Bezpieczny zapis plików: najpierw do pliku tymczasowego, potem podmiana. Zamknięcie okna w trakcie
zapisu zostawia stary plik zamiast uciętego."""
import json
import os
from pathlib import Path


def write_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)


def write_json(path: Path, data) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))


def read_json(path: Path, default):
    """Zawartość pliku JSON albo `default`, gdy pliku nie ma. Uszkodzony plik zostaje odłożony jako
    <nazwa>.zepsuty (i też zwracamy `default`), żeby program mógł działać dalej."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        os.replace(path, path.with_name(path.name + ".zepsuty"))
        print(f"UWAGA: plik {path.name} był uszkodzony - odłożony jako {path.name}.zepsuty, zaczynam od nowa")
        return default
