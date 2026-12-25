"""Профили 1С и чтение метаданных через внешнее соединение Windows."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys
from struct import calcsize

from com32 import run_com32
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


PROGID = "V83.COMConnector"
BITS = calcsize("P") * 8


def registration(bits):
    import winreg

    view = winreg.KEY_WOW64_32KEY if bits == 32 else winreg.KEY_WOW64_64KEY

    def value(path):
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, path, 0, winreg.KEY_READ | view) as key:
            return winreg.QueryValueEx(key, "")[0]

    try:
        clsid = value(PROGID + r"\CLSID")
        dll = value(fr"CLSID\{clsid}\InprocServer32")
        path = Path(os.path.expandvars(dll.strip('"')))
        return "найден" if path.is_file() else "файл DLL не найден"
    except FileNotFoundError:
        return "регистрация не найдена"
    except OSError:
        return "не удалось прочитать регистрацию"


def connector_error(exc):
    other = 32 if BITS == 64 else 64
    current = registration(BITS)
    alternate = registration(other)
    if current == "найден":
        hint = "Проверьте установку компонента COM-соединения 1С и его зависимости."
    elif alternate == "найден":
        hint = (f"Запустите приложение через {other}-разрядный Python с pywin32 "
                f"или установите {BITS}-разрядный компонент COM-соединения 1С.")
    else:
        hint = (f"Попросите администратора проверить или восстановить {BITS}-разрядный "
                "компонент COM-соединения в установщике платформы 1С 8.3.")
    return (f"Не удалось создать {PROGID}. Вход в базу ещё не выполнялся.\n"
            f"Windows 0x{exc.hresult & 0xffffffff:08X} — {exc.strerror}\n"
            f"Python {BITS} бит. Компонент {BITS} бит — {current}. "
            f"Компонент {other} бит — {alternate}.\n\n{hint}")


def _use_com32():
    return BITS == 64 and registration(64) != "найден" and registration(32) == "найден"


def check_connector():
    if _use_com32():
        run_com32()
        return (f"{PROGID} запущен. Python 64 бит, COM 1С 32 бита через Windows PowerShell.\n"
                "Соединение с сервером и вход Windows не проверялись.")
    return _with_connector(lambda _: f"{PROGID} запущен. Python {BITS} бит.\n"
                           "Соединение с сервером и вход Windows не проверялись.")


def _with_connector(action):
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise RuntimeError(f"Python {BITS} бит. Не удалось загрузить pywin32.\n"
                           f"В том же окружении выполните python -m pip install -r requirements.txt\n{exc}") from exc

    pythoncom.CoInitialize()
    try:
        try:
            connector = win32com.client.Dispatch(PROGID)
        except pythoncom.com_error as exc:
            raise RuntimeError(connector_error(exc)) from exc
        try:
            return action(connector)
        finally:
            del connector
    finally:
        pythoncom.CoUninitialize()


def load_live(base, target):
    connection = base.connection
    if _use_com32():
        return run_com32(connection, target)

    def fetch(connector):
        import pythoncom

        try:
            session = connector.Connect(connection)
        except pythoncom.com_error as exc:
            raise RuntimeError(f"{PROGID} запущен. Ошибка подключения к базе "
                               f"(0x{exc.hresult & 0xffffffff:08X}). Проверьте адрес, версию 1С, "
                               "вход Windows и право внешнего соединения.\n" + str(exc)) from exc
        return metadata_fields(session.Metadata, target)

    return _with_connector(fetch)
