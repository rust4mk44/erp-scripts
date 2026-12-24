import time
import tkinter as tk
from unittest import TestCase
from unittest.mock import patch

from bases import Base
from inspector import Field
from window import DEMO, EXAMPLE, OFFLINE, SAMPLE, Window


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
