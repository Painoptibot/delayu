# -*- coding: utf-8 -*-
"""Сборка ZIP проверочного экземпляра ПО «ДелаЮ» для экспертизы реестра Минцифры.

Результат: dist/registry-expert/Delau-expert-instance-v1.0.zip
Внутри — исходники + Docker Compose + документация Word + README.

Запуск:
  python scripts/build_registry_expert_docs.py
  python scripts/build_registry_expert_package.py
"""
from __future__ import annotations

import shutil
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "dist" / "registry-expert"
VERSION = "1.0"
ZIP_NAME = f"Delau-expert-instance-v{VERSION}.zip"

# Каталоги/файлы, которые не входят в проверочный экземпляр
EXCLUDE_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".idea",
    ".vscode",
    ".superpowers",
    "node_modules",
    "media",
    "staticfiles",
    "dist",
    "build",
    "htmlcov",
    "agent-transcripts",
    "terminals",
}
EXCLUDE_FILE_SUFFIXES = {".pyc", ".pyo", ".log", ".sqlite3"}
EXCLUDE_FILE_NAMES = {
    ".env",
    ".env.local",
    ".db-credentials",
    ".DS_Store",
    "Thumbs.db",
}
# Тяжёлые/нерелевантные для экспертизы каталоги (оставляем docs/word и docs/registry-expert)
EXCLUDE_PATH_PREFIXES = (
    "docs/tz-source/",
    "docs/marketing/",
    "docs/superpowers/",
    "docs/uzv/",
    ".cursor/",
)


def _should_skip(rel: Path) -> bool:
    parts = rel.parts
    if any(p in EXCLUDE_DIR_NAMES for p in parts):
        return True
    if rel.name in EXCLUDE_FILE_NAMES:
        return True
    if rel.suffix.lower() in EXCLUDE_FILE_SUFFIXES:
        return True
    posix = rel.as_posix()
    if any(posix.startswith(pref) or f"/{pref}" in f"/{posix}" for pref in EXCLUDE_PATH_PREFIXES):
        return True
    # крупные бинарные КП/маркетинг в корне docs
    if posix.startswith("docs/") and rel.suffix.lower() in {".pdf"} and "word/" not in posix:
        if "Обоснование" in rel.name or posix.startswith("docs/KP-"):
            return True
    return False


def collect_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if _should_skip(rel):
            continue
        files.append(path)
    return sorted(files)


def ensure_docs() -> None:
    docs_script = ROOT / "scripts" / "build_registry_expert_docs.py"
    if docs_script.is_file():
        import runpy

        runpy.run_path(str(docs_script), run_name="__main__")


def write_manifest(staging: Path, file_count: int) -> None:
    text = (
        f"ПО: ДелаЮ\n"
        f"Правообладатель: Худяева Ирина Сергеевна\n"
        f"Версия экземпляра: {VERSION}\n"
        f"Дата сборки: {date.today().isoformat()}\n"
        f"Файлов в комплекте: {file_count}\n"
        f"ТСЗАП: отсутствуют\n"
        f"Лицензионные ключи / активация: не применяются\n"
        f"Запуск: docker compose -f deploy/expert/docker-compose.yml up --build -d\n"
        f"URL после запуска: http://127.0.0.1:8000/auth/login/\n"
        f"Учётки: uzhv_spec/uzhv_spec, uzhv_admin/uzhv_admin\n"
        f"Поддержка: support@delau.tech\n"
    )
    (staging / "MANIFEST-EKSPERTIZA.txt").write_text(text, encoding="utf-8")


def main() -> None:
    print("Обновление Word-документов…")
    ensure_docs()

    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    staging = OUT_DIR / "Delau-expert-instance"
    staging.mkdir(parents=True)

    files = collect_files()
    print(f"Копирование {len(files)} файлов…")
    for src in files:
        rel = src.relative_to(ROOT)
        dest = staging / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    # README на верхний уровень комплекта
    readme_src = ROOT / "docs" / "registry-expert" / "README-EKSPERTIZA.md"
    if readme_src.is_file():
        shutil.copy2(readme_src, staging / "README-EKSPERTIZA.md")

    write_manifest(staging, len(files))

    zip_path = OUT_DIR / ZIP_NAME
    print(f"Упаковка {zip_path.name}…")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in staging.rglob("*"):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(OUT_DIR).as_posix())

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"Готово: {zip_path} ({size_mb:.1f} МБ)")
    print("Выложите ZIP по стабильной ссылке и укажите её в поле")
    print("«ссылка на экземпляр программного обеспечения для проведения экспертной проверки».")


if __name__ == "__main__":
    main()
