"""Связь элементов управляемой формы с полями запроса 1С."""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import unquote
import xml.etree.ElementTree as ET


KINDS = {"Документ": "Documents", "Справочник": "Catalogs"}
STANDARD = {"Документ": ("Ссылка", "Дата", "Номер", "Проведен", "ПометкаУдаления"),
            "Справочник": ("Ссылка", "Код", "Наименование", "ПометкаУдаления")}
IDENT = r"[^\W\d]\w*"


@dataclass(frozen=True)
class Target:
    kind: str
    name: str
    form: str = ""

    @property
    def table(self):
        return f"{self.kind}.{self.name}"


def parse_link(text):
    value = unquote(text.strip())
    link = re.search(r"(?:^|[#/])e1cib/(data|list|form)/([^?#&]+)", value, re.I)
    path = link[2] if link else value
    match = re.fullmatch(rf"(Документ|Document|Справочник|Catalog)\.({IDENT})"
                         rf"(?:\.(?:Форма|Form)\.({IDENT}))?", path, re.I)
    if not match:
        raise ValueError("Нужна ссылка e1cib на документ или справочник, например Документ.ЗаказКлиента.")
    kind = "Документ" if match[1].lower() in ("документ", "document") else "Справочник"
    return Target(kind, match[2], match[3] or "")


@dataclass(frozen=True)
class Field:
    name: str
    title: str
    section: str = ""

    @property
    def path(self):
        return f"{self.section}.{self.name}" if self.section else self.name

    def query(self, target):
        table = target.table + (f".{self.section}" if self.section else "")
        return (f"ВЫБРАТЬ\n    Т.{self.name}\nИЗ\n    {table} КАК Т\n"
                "ГДЕ\n    Т.Ссылка = &Ссылка")


@dataclass(frozen=True)
class Result:
    title: str
    form: str
    path: str
    field: Field | None
    detail: str
    control: str = ""

    def matches(self, text):
        def key(s):
            return re.sub(r"[\W_]", "", s.casefold().replace("ё", "е"))
        return key(text) in key(" ".join((self.title, self.control, self.path,
                                          self.field.title if self.field else "")))


def read_xml(path):
    root = ET.parse(path).getroot()
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    return root


def caption(node, path):
    items = node.findall(path + "/item")
    for item in items:
        if item.findtext("lang") == "ru":
            return item.findtext("content") or ""
    return node.findtext(path + "/item/content") or ""


def xml_fields(path, target):
    root = read_xml(path)
    obj = root.find(KINDS[target.kind][:-1])
    if obj is None or obj.findtext("Properties/Name", "").casefold() != target.name.casefold():
        raise ValueError(f"В файле {path.name} нет объекта {target.table}.")

    def attributes(parent, section=""):
        for item in parent.findall("ChildObjects/Attribute"):
            name = item.findtext("Properties/Name")
            if name:
                yield Field(name, caption(item, "Properties/Synonym") or name, section)

    fields = list(attributes(obj))
    for section in obj.findall("ChildObjects/TabularSection"):
        name = section.findtext("Properties/Name")
        if name:
            fields.extend(attributes(section, name))
            fields.append(Field("НомерСтроки", "Номер строки", name))
    for name in STANDARD[target.kind]:
        if name in ("Номер", "Код", "Наименование"):
            prop = {"Номер": "NumberLength", "Код": "CodeLength", "Наименование": "DescriptionLength"}[name]
            if obj.findtext("Properties/" + prop) == "0":
                continue
        fields.append(Field(name, name))
    return fields


def form_results(path, fields):
    root = read_xml(path)
    primary = [a for a in root.findall("Attributes/Attribute") if a.findtext("MainAttribute") == "true"]
    main = {a.get("name") for a in primary
            if any("DocumentObject." in t.text or "CatalogObject." in t.text
                   for t in a.findall("Type/Type") if t.text)
            or (a.find("Type") is None and a.get("name") in ("Объект", "Object"))}
    if not primary:
        main = {"Объект", "Object"}
    module = path.parent / "Form" / "Module.bsl"
    lines = module.read_text(encoding="utf-8-sig").splitlines() if module.is_file() else []
    for element in root.findall(".//DataPath/.."):
        data = element.findtext("DataPath", "").strip()
        if not data or element.tag == "Table":
            continue
        control = element.get("name", "")
        head, _, tail = data.partition(".")
        field = fields.get(tail.casefold()) if head in main else None
        title = caption(element, "Title") or (field.title if field else control or data)
        if field:
            detail = f"Путь в Form.xml совпадает с реквизитом {field.path}."
        else:
            detail = ("Прямой реквизит не подтверждён. Проверьте модуль формы, "
                      "запрос динамического списка или заполнение в расширении.")
            token = re.compile(rf"(?<!\w){re.escape(data.split('.')[-1])}(?!\w)", re.I)
            hits = [f"{n}  {line.strip()[:200]}" for n, line in enumerate(lines, 1)
                    if token.search(line) and not line.lstrip().startswith("//")]
            if hits:
                detail += "\nУпоминания в Module.bsl (до 5 строк)\n" + "\n".join(hits[:5])
        yield Result(title, path.parents[1].name, data, field, detail, control)


def inspect_target(target, folder=None, live_fields=None):
    directory = Path(folder) / KINDS[target.kind] if folder else None
    fields = live_fields
    if fields is None:
        if directory is None:
            raise ValueError("Выберите каталог выгрузки конфигурации.")
        obj = directory / (target.name + ".xml")
        fields = xml_fields(obj, target) if obj.is_file() else []
    for f in fields:
        if not re.fullmatch(IDENT, f.name) or (f.section and not re.fullmatch(IDENT, f.section)):
            raise ValueError("Недопустимое имя реквизита или табличной части в метаданных.")
    by_path = {f.path.casefold(): f for f in fields}
    results = []
    if directory:
        forms = directory / target.name / "Forms"
        for path in sorted(forms.glob("*/Ext/Form.xml")):
            if not target.form or path.parents[1].name.casefold() == target.form.casefold():
                results.extend(form_results(path, by_path))
    used = {r.field for r in results}
    for field in fields:
        if field not in used:
            results.append(Result(field.title, "Метаданные", field.path, field,
                                  "Реквизит есть в метаданных. Его вывод на форму не подтверждён."))
    if not results:
        raise ValueError(f"Не найдено полей {target.table}. Проверьте ссылку и корень выгрузки.")
    return results
