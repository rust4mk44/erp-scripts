"""Локальный вызов 32-разрядного COM 1С из 64-разрядного процесса."""
import json
import os
from pathlib import Path
import subprocess

from inspector import Field, KINDS


# Команда неизменна. Данные пользователя передаются только через stdin в JSON.
_COMMAND = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$stage = 'Запуск 32-разрядного COM'
try {
    if ([IntPtr]::Size -ne 4) { throw 'Ожидался 32-разрядный процесс.' }
    $request = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
    $connector = New-Object -ComObject V83.COMConnector
    if (!$request.connection) {
        [Console]::Write('[]')
        exit 0
    }
    $stage = 'COM запущен. Подключение к базе'
    $session = $connector.Connect($request.connection)
    $stage = 'COM запущен. Чтение метаданных'
    $kind = $request.kind
    $obj = $session.Metadata.$kind.Find($request.name)
    if ($null -eq $obj) { throw ('Объект не найден в базе — ' + $request.name) }

    function Read-Fields($attributes, $section = '') {
        $count = $attributes.Count()
        for ($i = 0; $i -lt $count; $i++) {
            $attr = $attributes.Get($i)
            $name = [string]$attr.Name
            $title = [string]$attr.Synonym
            if (!$title) { $title = $name }
            @{ name = $name; title = $title; section = $section }
        }
    }
    $rows = @(
        Read-Fields $obj.Attributes
        Read-Fields $obj.StandardAttributes
        $sections = $obj.TabularSections
        $count = $sections.Count()
        for ($i = 0; $i -lt $count; $i++) {
            $section = $sections.Get($i)
            Read-Fields $section.Attributes $section.Name
            @{ name = 'НомерСтроки'; title = 'Номер строки'; section = [string]$section.Name }
        }
    )
    [Console]::Write((ConvertTo-Json -InputObject $rows -Compress))
} catch {
    $cause = $_.Exception.GetBaseException()
    [Console]::Write(('{0} (0x{1:X8}). {2}' -f $stage, $cause.HResult, $cause.Message))
    exit 1
}
"""


def run_com32(connection=None, target=None):
    shell = Path(os.environ["SystemRoot"]) / "SysWOW64/WindowsPowerShell/v1.0/powershell.exe"
    request = {}
    if connection:
        request = dict(connection=connection, kind=KINDS[target.kind], name=target.name)
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", _COMMAND],
            input=json.dumps(request), capture_output=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=120 if connection else 30,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Истекло время ожидания ответа 32-разрядного процесса 1С.") from exc
    except OSError as exc:
        raise RuntimeError("Не запустился Windows PowerShell x86. Используйте 32-разрядный "
                           f"Python с pywin32 или компонент 1С x64.\n{exc}") from exc
    if result.returncode:
        detail = result.stdout.strip() or result.stderr.strip() or f"Код завершения {result.returncode}"
        raise RuntimeError(f"V83.COMConnector, 32 бита. {detail}")
    try:
        return [Field(**row) for row in json.loads(result.stdout)]
    except (ValueError, TypeError) as exc:
        raise RuntimeError("Некорректный ответ от 32-разрядного процесса 1С.") from exc
