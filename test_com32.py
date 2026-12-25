import os
from pathlib import Path
from subprocess import CompletedProcess
from unittest import TestCase, skipUnless
from unittest.mock import patch

import bases
import com32
from inspector import Field, Target


class ConnectorRoutingTests(TestCase):
    def test_restricted_powershell_message(self):
        for output, error in ((b"RestrictedPowerShellLanguage\r\n", b""),
                              (b"", b"\x8d\xa5 CannotCreateTypeConstrainedLanguage")):
            with self.assertRaisesRegex(RuntimeError, "ERP-Inspector-x86.exe"):
                com32._read_output(CompletedProcess([], 1, output, error))

    def test_error_decoding(self):
        for encoding in ("utf-8", "oem" if os.name == "nt" else "cp866"):
            with self.assertRaisesRegex(RuntimeError, "Ошибка COM"):
                com32._read_output(CompletedProcess([], 1, b"", "Ошибка COM".encode(encoding)))

    @skipUnless(os.name == "nt" and bases.BITS == 32, "Python x86")
    def test_native_x86_without_powershell(self):
        with patch("bases.PROGID", "Scripting.Dictionary"), patch("bases.run_com32") as bridge:
            self.assertIn("Python 32 бит", bases.check_connector())
            bridge.assert_not_called()

    @patch("bases.BITS", 64)
    @patch("bases.registration", side_effect=lambda bits: "найден" if bits == 32 else "регистрация не найдена")
    @patch("bases.run_com32")
    def test_check_and_load_use_same_32_bit_component(self, run, _):
        self.assertIn("32 бита", bases.check_connector())
        run.assert_called_once_with()
        target = Target("Документ", "ЗаказКлиента")
        base = bases.Base("host", "База")
        run.return_value = [Field("Дата", "Дата")]
        self.assertEqual(bases.load_live(base, target), run.return_value)
        run.assert_called_with(base.connection, target)
        with self.assertRaises(ValueError):
            bases.load_live(bases.Base("host", "bad;ref"), target)
        self.assertEqual(run.call_count, 2)

    @patch("bases.registration", return_value="найден")
    @patch("bases._with_connector", return_value="native")
    def test_prefer_matching_component(self, native, _):
        for bits in (32, 64):
            with patch("bases.BITS", bits):
                self.assertEqual(bases.check_connector(), "native")
                self.assertEqual(bases.load_live(bases.Base("host", "erp"), Target("Документ", "Заказ")), "native")
        self.assertEqual(native.call_count, 4)


@skipUnless(os.name == "nt" and Path(os.environ["SystemRoot"], "SysWOW64").is_dir(), "Windows x64")
class PowerShellTests(TestCase):
    def test_32_bit_com_activation(self):
        with patch.object(com32, "_COMMAND", com32._COMMAND.replace("V83.COMConnector", "Scripting.Dictionary")):
            self.assertEqual(com32.run_com32(), [])

    def test_read_metadata_over_pipes(self):
        # Двойник только для API 1С. Процесс x86 и обмен JSON настоящие.
        fixture = r"""
        function Collection($item) {
            $list = [pscustomobject]@{item = $item}
            $list | Add-Member ScriptMethod Count {return 1}
            $list | Add-Member ScriptMethod Get {param($index) return $this.item}
            return $list
        }
        $docs = [pscustomobject]@{}
        $docs | Add-Member ScriptMethod Find {
            param($name)
            if ($name -ne 'ЗаказКлиента') { return $null }
            $price = Collection ([pscustomobject]@{Name='Цена';Synonym='Цена продажи'})
            return [pscustomobject]@{
                Attributes = Collection ([pscustomobject]@{Name='Партнер';Synonym='Покупатель'})
                StandardAttributes = Collection ([pscustomobject]@{Name='Дата';Synonym=''})
                TabularSections = Collection ([pscustomobject]@{Name='Товары';Attributes=$price})
            }
        }
        $connector = [pscustomobject]@{}
        $connector | Add-Member ScriptMethod Connect {
            param($cs)
            if (!$cs.Contains('База $test')) { throw 'Ошибка передачи параметров' }
            return [pscustomobject]@{Metadata=[pscustomobject]@{Documents=$docs}}
        }
        """
        command = com32._COMMAND.replace("$connector = New-Object -ComObject V83.COMConnector", fixture)
        connection = bases.Base("host", "База $test").connection
        with patch.object(com32, "_COMMAND", command):
            fields = com32.run_com32(connection, Target("Документ", "ЗаказКлиента"))
            self.assertEqual(fields, [Field("Партнер", "Покупатель"), Field("Дата", "Дата"),
                                      Field("Цена", "Цена продажи", "Товары"),
                                      Field("НомерСтроки", "Номер строки", "Товары")])
            with self.assertRaisesRegex(RuntimeError, "Объект не найден"):
                com32.run_com32(connection, Target("Документ", "Другой"))
