from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from urllib.parse import quote

from bases import Base, connector_error, metadata_fields, read_bases
from inspector import Field, Target, form_results, inspect_target, parse_link
from window import EXAMPLE, SAMPLE


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.order = parse_link(EXAMPLE)
        self.rows = inspect_target(self.order, SAMPLE)

    def test_links(self):
        self.assertEqual(parse_link("https://example.invalid/erp/#" + quote(EXAMPLE) + "?ref=abc"),
                         self.order)
        self.assertEqual(parse_link("e1c://server/base#e1cib/list/Catalog.Номенклатура"),
                         Target("Справочник", "Номенклатура"))
        self.assertEqual(parse_link("e1cib/form/Document.ЗаказКлиента.Form.ФормаДокумента").form,
                         "ФормаДокумента")
        for invalid in ("e1cib/data/Отчет.Заказ", "Документ..", "Справочник.Тест;ВЫБРАТЬ"):
            with self.assertRaises(ValueError):
                parse_link(invalid)

    def test_caption_differs_from_attribute(self):
        buyer, = [r for r in self.rows if r.matches("покупатель")]
        self.assertEqual(buyer.path, "Объект.Контрагент")
        self.assertEqual(buyer.form, "ФормаДокумента")
        self.assertIn("Т.Контрагент", buyer.field.query(self.order))
        self.assertIn("Документ.ЗаказКлиента КАК Т", buyer.field.query(self.order))

    def test_section(self):
        item, = [r for r in self.rows if r.matches("товары количество")]
        query = item.field.query(self.order)
        self.assertIn("Т.Количество", query)
        self.assertIn("Документ.ЗаказКлиента.Товары КАК Т", query)
        self.assertIn("Т.Ссылка = &Ссылка", query)

    def test_calculated_field(self):
        total, = [r for r in self.rows if r.title == "Итого"]
        self.assertIsNone(total.field)
        self.assertIn('Итого = Объект.Товары.Итог("Сумма")', total.detail)

    def test_no_matching_form(self):
        target = parse_link("Документ.ЗаказКлиента.Форма.Другая")
        rows = inspect_target(target, SAMPLE)
        self.assertTrue(all(r.form == "Метаданные" for r in rows))

    def test_live_metadata_wins_over_xml(self):
        rows = inspect_target(self.order, SAMPLE, [Field("Партнер", "Партнёр")])
        self.assertIsNone(rows[0].field)
        self.assertEqual(rows[-1].field.name, "Партнер")

    def test_dynamic_list_does_not_prove_storage(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "Ext/Form.xml"
            path.parent.mkdir()
            path.write_text('<Form><Attributes><Attribute name="Заказы"><MainAttribute>true</MainAttribute>'
                            '<Type><Type>cfg:DynamicList</Type></Type></Attribute></Attributes>'
                            '<InputField name="Дата"><DataPath>Заказы.Дата</DataPath></InputField></Form>',
                            encoding="utf-8")
            row, = form_results(path, {"дата": Field("Дата", "Дата")})
            self.assertIsNone(row.field)

    def test_catalog(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "Catalogs/Товары.xml"
            path.parent.mkdir()
            path.write_text("<MetaDataObject><Catalog><Properties><Name>Товары</Name>"
                            "<CodeLength>0</CodeLength></Properties></Catalog></MetaDataObject>", encoding="utf-8")
            target = parse_link("Справочник.Товары")
            rows = inspect_target(target, tmp)
            self.assertNotIn("Код", [r.path for r in rows])
            self.assertIn("Справочник.Товары КАК Т", rows[0].field.query(target))

    def test_ad_only(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "local.v8i"
            path.write_text('[ERP]\nConnect=Srvr="host:1541";Ref="База";Usr="ignored";Pwd="ignored";\n'
                            '[Локальная]\nConnect=File="C:\\local";', encoding="utf-8-sig")
            items = read_bases(path)
            self.assertEqual(list(items), ["ERP"])
            self.assertEqual(items["ERP"].connection, 'Srvr="host:1541";Ref="База";')
        with self.assertRaises(ValueError):
            _ = Base("host", 'ERP";Usr="a').connection

    @patch("bases.BITS", 64)
    def test_connector_error(self):
        error = NS(hresult=-2147221164, strerror="Класс не зарегистрирован")
        with patch("bases.registration", side_effect=["регистрация не найдена", "найден"]):
            message = connector_error(error)
        self.assertIn("0x80040154", message)
        self.assertIn("32-разрядный Python", message)
        self.assertIn("Вход в базу ещё не выполнялся", message)
        with patch("bases.registration", return_value="регистрация не найдена"):
            self.assertIn("установщике платформы", connector_error(error))

    def test_metadata_collection(self):
        def collection(*items):
            return NS(Count=lambda: len(items), Get=items.__getitem__)
        section = NS(Name="Товары", Attributes=collection(NS(Name="Цена", Synonym="Цена продажи")))
        obj = NS(Attributes=collection(), StandardAttributes=collection(NS(Name="Дата", Synonym="")),
                 TabularSections=collection(section))
        metadata = NS(Documents=NS(Find=lambda name: obj if name == self.order.name else None))
        fields = metadata_fields(metadata, self.order)
        self.assertEqual([f.path for f in fields], ["Дата", "Товары.Цена", "Товары.НомерСтроки"])
        with self.assertRaises(ValueError):
            metadata_fields(metadata, Target("Документ", "Другой"))


if __name__ == "__main__":
    unittest.main()
