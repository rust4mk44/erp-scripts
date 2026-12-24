import time
import tkinter as tk
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from bases import Base
from inspector import Field
from window import DEMO, EXAMPLE, OFFLINE, SAMPLE, Window, edit_shortcut


class WindowTests(TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        with patch("window.profiles", return_value={"Тест": Base("host", "erp")}):
            self.ui = Window(self.root)

    def wait_for_data(self):
        deadline = time.monotonic() + 4
        while self.ui.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.errors)
        self.assertFalse(self.ui.busy)

    def test_insert_link(self):
        self.ui.link.set("старое значение")
        with patch.object(self.root, "clipboard_get", return_value=" " + EXAMPLE + "\r\n"):
            self.ui.paste.invoke()
        self.assertEqual(self.ui.link.get(), EXAMPLE)
        with patch.object(self.root, "clipboard_get", side_effect=tk.TclError):
            self.ui.paste.invoke()
        self.assertEqual(self.ui.link.get(), EXAMPLE)

    def test_russian_shortcuts(self):
        # Подменяем буфер только в тестовом Tcl, сохраняя буфер пользователя.
        self.root.tk.eval("""
            rename clipboard original_clipboard
            proc clipboard {args} {
                if {[lindex $args 0] eq "append"} {set ::data [lindex $args end]} else {set ::data ""}
            }
            rename ::tk::GetSelection ::tk::original_selection
            proc ::tk::GetSelection {args} {return $::data}
        """)
        entry = self.ui.link_entry
        self.ui.link.set(EXAMPLE)
        for key, char in [(65, "ф"), (67, "с"), (88, "ч"), (86, "м")]:
            event = SimpleNamespace(widget=entry, keycode=key, char=char, state=4)
            self.assertEqual(edit_shortcut(event), "break")
            if key == 67:
                self.assertEqual(self.root.tk.getvar("data"), EXAMPLE)
            if key == 88:
                self.assertEqual(entry.get(), "")
        self.assertEqual(entry.get(), EXAMPLE)

    def test_check_does_not_connect_or_need_link(self):
        with patch("window.check_connector", side_effect=RuntimeError("0x80040154")), \
                patch("window.load_live") as connect, patch.object(self.ui, "report") as report:
            self.ui.check.invoke()
            self.wait_for_data()
            connect.assert_not_called()
            self.assertEqual(report.call_args.args[1], "0x80040154")
            self.assertTrue(self.ui.check.instate(["!disabled"]))

    @patch("window.messagebox.showerror", side_effect=AssertionError)
    def test_select_filter_and_copy(self, _):
        ui = self.ui
        self.assertEqual(ui.server.get(), "host")
        ui.link.set(EXAMPLE)
        with patch("window.load_live", return_value=[Field("Дата", "Дата")]) as live:
            ui.run.invoke()
            self.wait_for_data()
            live.assert_called_once_with(Base("host", "erp"), ui.target)
        self.assertIn("Т.Дата", ui.query)
        ui.source.set(DEMO)
        ui.select_source()
        self.wait_for_data()
        ui.filter.set("Количество")
        self.root.update()
        self.assertIn("Товары КАК Т", ui.query)
        with patch.object(self.root, "clipboard_clear"), patch.object(self.root, "clipboard_append") as copy:
            ui.copy.invoke()
            copy.assert_called_once_with(ui.query)
        ui.filter.set("Итого")
        self.root.update()
        self.assertFalse(ui.query)
        self.assertTrue(ui.copy.instate(["disabled"]))
        ui.source.set(OFFLINE)
        ui.select_source()
        ui.folder.set(str(SAMPLE))
        ui.link.set(EXAMPLE)
        ui.run.invoke()
        self.wait_for_data()
        self.assertIn("Т.Контрагент", ui.query)
        ui.link.set("Справочник.Товары")
        self.assertFalse(ui.query)
        self.assertFalse(ui.table.get_children())
