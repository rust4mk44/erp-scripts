"""Профили 1С и чтение метаданных через внешнее соединение Windows."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys

from inspector import Field, KINDS


@dataclass(frozen=True)
class Base:
    server: str
    ref: str

    @property
    def connection(self):
        if not all(x.strip() and not re.search(r'[";\x00-\x1f]', x) for x in (self.server, self.ref)):
            raise ValueError("Укажите сервер и имя базы без кавычек и точки с запятой.")
        return f'Srvr="{self.server.strip()}";Ref="{self.ref.strip()}";'


def read_bases(path):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="cp1251")
    profiles = {}
    name = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1]
        elif name and line.partition("=")[0].strip().lower() == "connect":
            values = {}
            for part in line.partition("=")[2].split(";"):
                key, _, value = part.partition("=")
                values[key.strip().lower()] = value.strip().strip('"')
            if values.get("srvr") and values.get("ref"):
                profiles[name] = Base(values["srvr"], values["ref"])
    return profiles


def profiles():
    result = {}
    appdata = Path(os.environ.get("APPDATA", Path.home()))
    program = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
    for path in (appdata / "1C/1CEStart/ibases.v8i", program.with_name("bases.v8i")):
        if path.is_file():
            result.update(read_bases(path))
    return result


def metadata_fields(metadata, target):
    obj = getattr(metadata, KINDS[target.kind]).Find(target.name)
    if obj is None:
        raise ValueError(f"В выбранной базе нет объекта {target.table}.")

    def items(collection):
        for index in range(collection.Count()):
            yield collection.Get(index)

    def attributes(collection, section=""):
        for attr in items(collection):
            yield Field(attr.Name, str(attr.Synonym or attr.Name), section)

    fields = list(attributes(obj.Attributes))
    fields.extend(attributes(obj.StandardAttributes))
    for section in items(obj.TabularSections):
        fields.extend(attributes(section.Attributes, section.Name))
        fields.append(Field("НомерСтроки", "Номер строки", section.Name))
    return fields


def load_live(base, target):
    connection = base.connection
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise RuntimeError("Для подключения к 1С установите pywin32 в этот Python.") from exc

    def fetch():
        try:
            connector = win32com.client.Dispatch("V83.COMConnector")
        except pythoncom.com_error as exc:
            raise RuntimeError("Не удалось открыть V83.COMConnector. Проверьте установку "
                               "компонента COM-соединения 1С и разрядность Python.") from exc
        try:
            session = connector.Connect(connection)
        except pythoncom.com_error as exc:
            raise RuntimeError("Не удалось подключиться к базе. Проверьте адрес, версию 1С, "
                               "вход Windows и право внешнего соединения.\n" + str(exc)) from exc
        return metadata_fields(session.Metadata, target)

    pythoncom.CoInitialize()
    try:
        return fetch()
    finally:
        pythoncom.CoUninitialize()
