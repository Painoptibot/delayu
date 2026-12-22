"""Источники данных ПК SAUMI: каталог CSV-выгрузок таблиц или база Oracle (oracledb, thin-режим)."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from pathlib import Path

BATCH = 5000
TABLE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]*$")


class SourceError(ValueError):
    pass


class CsvSource:
    """Каталог с файлами <ТАБЛИЦА>.csv; первая строка — имена столбцов."""

    kind = "csv"

    def __init__(self, path: str | Path, *, encoding: str = "utf-8", delimiter: str = ";"):
        self.root = Path(path)
        if not self.root.is_dir():
            raise SourceError(f"Каталог выгрузки не найден: {self.root}")
        self.encoding = encoding
        self.delimiter = delimiter

    def _file(self, table: str) -> Path:
        for candidate in (self.root / f"{table}.csv", self.root / f"{table.lower()}.csv", self.root / f"{table.upper()}.csv"):
            if candidate.exists():
                return candidate
        raise SourceError(f"Нет файла таблицы {table}.csv в {self.root}")

    def has_table(self, table: str) -> bool:
        try:
            self._file(table)
        except SourceError:
            return False
        return True

    def columns(self, table: str) -> list[str]:
        with self._file(table).open(encoding=self.encoding, newline="") as fh:
            return [c.strip() for c in next(csv.reader(fh, delimiter=self.delimiter), [])]

    def rows(self, table: str) -> Iterator[list[str]]:
        with self._file(table).open(encoding=self.encoding, newline="") as fh:
            reader = csv.reader(fh, delimiter=self.delimiter)
            next(reader, None)
            yield from reader

    def file_path(self, relative: str) -> Path:
        path = (self.root / "files" / relative).resolve()
        if not str(path).startswith(str((self.root / "files").resolve())):
            raise SourceError(f"Путь файла вне каталога выгрузки: {relative}")
        return path


class OracleSource:
    """Чтение таблиц SAUMI из Oracle: SELECT * пакетами; строки приводятся к тексту."""

    kind = "oracle"

    def __init__(self, dsn: str, *, user: str, password: str, schema: str = "", files_root: str = ""):
        try:
            import oracledb
        except ImportError as exc:
            raise SourceError("Не установлен пакет oracledb (pip install oracledb)") from exc
        self.connection = oracledb.connect(user=user, password=password, dsn=dsn)
        self.schema = schema
        self.files_root = Path(files_root) if files_root else None

    def _name(self, table: str) -> str:
        if not TABLE_NAME.match(table) or (self.schema and not TABLE_NAME.match(self.schema)):
            raise SourceError(f"Недопустимое имя таблицы: {table}")
        return f"{self.schema}.{table}" if self.schema else table

    def has_table(self, table: str) -> bool:
        import oracledb

        cursor = self.connection.cursor()
        try:
            cursor.execute(f"SELECT * FROM {self._name(table)} WHERE 1 = 0")
        except oracledb.DatabaseError:
            return False
        return True

    def columns(self, table: str) -> list[str]:
        cursor = self.connection.cursor()
        cursor.execute(f"SELECT * FROM {self._name(table)} WHERE 1 = 0")
        return [d[0] for d in cursor.description]

    def rows(self, table: str) -> Iterator[list[str]]:
        cursor = self.connection.cursor()
        cursor.arraysize = BATCH
        cursor.execute(f"SELECT * FROM {self._name(table)}")
        while True:
            batch = cursor.fetchmany()
            if not batch:
                break
            for row in batch:
                yield [_text(v) for v in row]

    def file_path(self, relative: str) -> Path:
        if self.files_root is None:
            raise SourceError("Не задан каталог файлов SAUMI (--files-root)")
        path = (self.files_root / relative).resolve()
        if not str(path).startswith(str(self.files_root.resolve())):
            raise SourceError(f"Путь файла вне каталога: {relative}")
        return path


def _text(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "read"):
        value = value.read()
    return str(value)


def open_source(spec: str, *, encoding: str = "utf-8", delimiter: str = ";", files_root: str = ""):
    """csv:<каталог> или oracle:<user>/<password>@<host>:<port>/<service>[#<schema>]."""
    kind, _, rest = spec.partition(":")
    if kind == "csv":
        return CsvSource(rest, encoding=encoding, delimiter=delimiter)
    if kind == "oracle":
        rest, _, schema = rest.partition("#")
        credentials, _, dsn = rest.rpartition("@")
        user, _, password = credentials.partition("/")
        if not (user and dsn):
            raise SourceError("Формат: oracle:user/password@host:port/service[#schema]")
        return OracleSource(dsn, user=user, password=password, schema=schema, files_root=files_root)
    raise SourceError("Источник задаётся как csv:<каталог> или oracle:<user>/<password>@<dsn>")
