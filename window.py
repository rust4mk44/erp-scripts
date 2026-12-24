from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from bases import Base, check_connector, load_live, profiles
from inspector import inspect_target, parse_link


DEMO = "Пример • без подключения"
OFFLINE = "Выгрузка XML • без подключения"
MANUAL = "Сервер 1С • Windows / AD"
EXAMPLE = "e1cib/data/Документ.ЗаказКлиента"
SAMPLE = Path(__file__).with_name("demo")


def edit_shortcut(event):
    # Windows передаёт одинаковый виртуальный код физической клавиши в RU и EN.
    action = {65: "SelectAll", 67: "Copy", 86: "Paste", 88: "Cut"}.get(event.keycode)
    if action and not event.state & 0x8:
        event.widget.event_generate(f"<<{action}>>")
        return "break"


def enable_editing(widget):
    if widget.tk.call("tk", "windowingsystem") == "win32":
        widget.bind("<Control-KeyPress>", edit_shortcut)
    menu = tk.Menu(widget, tearoff=False)
    for title, key, action in (("Копировать", "C", "Copy"), ("Вырезать", "X", "Cut"),
                               ("Вставить", "V", "Paste"), ("Выделить всё", "A", "SelectAll")):
        menu.add_command(label=title, accelerator="Ctrl+" + key,
                         command=lambda a=action: widget.event_generate(f"<<{a}>>"))

    def popup(event):
        widget.focus_set()
        selected = bool(widget.tag_ranges("sel")) if isinstance(widget, tk.Text) else widget.selection_present()
        editable = str(widget.cget("state")) == "normal"
        for i, available in enumerate((selected, selected and editable, editable)):
            menu.entryconfigure(i, state="normal" if available else "disabled")
        menu.tk_popup(event.x_root, event.y_root)

    widget.bind("<Button-3>", popup)


class Window:
    def __init__(self, root):
        self.root = root
        self.rows = []
        self.query = ""
        self.busy = False
        self.queue = Queue()
        root.title("1С ERP  •  Источник поля")
        root.minsize(830, 580)
        root.geometry(f"990x{max(580, min(760, root.winfo_screenheight() - 100))}")
        style = ttk.Style()
        style.configure("Treeview", rowheight=27)
        box = ttk.Frame(root, padding=18)
        box.pack(fill="both", expand=True)
        box.columnconfigure(1, weight=1)
        box.rowconfigure(7, weight=3)
        box.rowconfigure(9, weight=2)
        ttk.Label(box, text="От поля формы к запросу", font=("Segoe UI", 16, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        try:
            self.bases = {"AD  •  " + k: v for k, v in profiles().items()}
        except (OSError, UnicodeError) as exc:
            messagebox.showwarning("Список баз недоступен", str(exc))
            self.bases = {}

        def label(row, text):
            ttk.Label(box, text=text).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=6)

        label(1, "База 1С")
        self.source = ttk.Combobox(box, state="readonly", values=[*self.bases, MANUAL, OFFLINE, DEMO])
        self.source.grid(row=1, column=1, sticky="ew")
        self.check = ttk.Button(box, text="Проверить COM", command=lambda: self.start(check_only=True))
        self.check.grid(row=1, column=2, sticky="ew", padx=(10, 0))
        self.source.bind("<<ComboboxSelected>>", self.select_source)
        self.server, self.ref, self.folder, self.link, self.filter = [tk.StringVar() for _ in range(5)]
        self.address = ttk.Frame(box)
        self.address.grid(row=2, column=0, columnspan=3, sticky="ew", pady=4)
        self.address_entries = []
        for col, title, var in [(0, "Сервер 1С", self.server), (2, "Имя базы", self.ref)]:
            ttk.Label(self.address, text=title).grid(row=0, column=col, padx=(0, 10))
            entry = ttk.Entry(self.address, textvariable=var)
            entry.grid(row=0, column=col+1, sticky="ew", padx=(0, 10))
            self.address_entries.append(entry)
            self.address.columnconfigure(col+1, weight=1)

        label(3, "Выгрузка XML")
        self.xml = ttk.Entry(box, textvariable=self.folder)
        self.xml.grid(row=3, column=1, sticky="ew")
        self.browse = ttk.Button(box, text="Выбрать папку…", command=self.choose_folder)
        self.browse.grid(row=3, column=2, padx=(10, 0), sticky="ew")
        label(4, "Ссылка 1С")
        link_box = ttk.Frame(box)
        link_box.grid(row=4, column=1, sticky="ew")
        self.link_entry = ttk.Entry(link_box, textvariable=self.link)
        self.link_entry.pack(side="left", fill="x", expand=True)
        self.paste = ttk.Button(link_box, text="Вставить", command=self.paste_link)
        self.paste.pack(side="right", padx=(6, 0))
        self.run = ttk.Button(box, text="Разобрать", command=self.start)
        self.run.grid(row=4, column=2, padx=(10, 0), sticky="ew")
        label(5, "Поиск поля")
        self.search = ttk.Entry(box, textvariable=self.filter)
        self.search.grid(row=5, column=1, columnspan=2, sticky="ew")
        self.status = ttk.Label(box, foreground="#235a80", wraplength=780)
        self.status.grid(row=6, column=0, columnspan=3, sticky="w", pady=6)
        panel = ttk.Frame(box)
        panel.grid(row=7, column=0, columnspan=3, sticky="nsew")
        self.table = ttk.Treeview(panel, columns=("name", "form", "path", "type"), height=7,
                                  show="headings", selectmode="browse")
        for key, title, width in zip(self.table["columns"],
                                     ("Подпись / имя", "Источник", "Путь к данным", "Для запроса"),
                                     (165, 180, 295, 135)):
            self.table.heading(key, text=title, anchor="w")
            self.table.column(key, width=width, minwidth=70)
        scrollbar = ttk.Scrollbar(panel, orient="vertical", command=self.table.yview)
        scrollbar.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.details)
        self.info = ttk.Label(box, wraplength=750)
        self.info.grid(row=8, column=0, columnspan=2, sticky="w", pady=8)
        self.copy = ttk.Button(box, text="Копировать запрос", command=self.copy_query)
        self.copy.grid(row=8, column=2, sticky="e", pady=8)
        self.output = ScrolledText(box, font=("Consolas", 11), height=7, wrap="word", state="disabled")
        self.output.grid(row=9, column=0, columnspan=3, sticky="nsew")
        for widget in (*self.address_entries, self.xml, self.link_entry, self.search, self.output):
            enable_editing(widget)
        self.filter.trace_add("write", self.show_rows)
        self.version = 0
        for var in (self.link, self.folder, self.server, self.ref):
            var.trace_add("write", self.reset)
        root.bind("<Return>", lambda _: self.start())
        self.source.set(next(iter(self.bases), DEMO))
        self.select_source()

    def paste_link(self):
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            text = ""
        if not text:
            self.status.configure(text="В буфере нет доступного текста. Скопируйте ссылку в 1С.")
            return
        self.link.set(text)
        self.link_entry.focus_set()
        self.link_entry.icursor("end")
        self.link_entry.xview_moveto(0)

    def choose_folder(self):
        folder = filedialog.askdirectory(title="Корень выгрузки с Documents или Catalogs")
        if folder:
            self.folder.set(folder)

    def select_source(self, *_):
        mode = self.source.get()
        profile = self.bases.get(mode, Base("", ""))
        self.server.set(profile.server)
        self.ref.set(profile.ref)
        if mode in (DEMO, OFFLINE):
            self.address.grid_remove()
        else:
            self.address.grid()
            for entry in self.address_entries:
                entry.configure(state="normal" if mode == MANUAL else "readonly")
        for widget in (self.xml, self.browse):
            widget.configure(state="disabled" if mode == DEMO else "normal")
        self.folder.set("")
        self.filter.set("")
        if mode == DEMO:
            self.link.set(EXAMPLE)
            self.start()
        elif self.link.get() == EXAMPLE:
            self.link.set("")

    def reset(self, *_):
        self.version += 1
        self.rows = []
        self.show_rows()
        self.status.configure(text="Выберите корень выгрузки и вставьте ссылку." if self.source.get() == OFFLINE
                              else "Вход от имени текущего пользователя Windows. XML нужен для проверки привязок формы.")

    def start(self, check_only=False):
        if self.busy:
            return
        if check_only:
            self.launch(check_connector, None)
            return
        self.reset()
        mode = self.source.get()
        folder = SAMPLE if mode == DEMO else self.folder.get().strip()
        try:
            target = parse_link(self.link.get())
            if folder and not Path(folder).is_dir():
                raise ValueError("Папка выгрузки не найдена.")
            if mode == OFFLINE and not folder:
                raise ValueError("Выберите папку выгрузки.")
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        base = None if mode in (DEMO, OFFLINE) else Base(self.server.get(), self.ref.get())

        def inspect():
            fields = load_live(base, target) if base else None
            return inspect_target(target, folder, fields)

        self.launch(inspect, target)

    def launch(self, task, target):
        version = self.version

        def worker():
            try:
                result = task()
            except Exception as exc:
                result = str(exc) or type(exc).__name__
            self.queue.put((version, target, result))

        self.busy = True
        self.check.configure(state="disabled")
        self.run.configure(state="disabled")
        self.source.configure(state="disabled")
        if target is not None:
            self.status.configure(text="Читаю метаданные…")
        Thread(target=worker, daemon=True).start()
        self.root.after(60, self.finish)

    def finish(self):
        try:
            version, target, result = self.queue.get_nowait()
        except Empty:
            self.root.after(60, self.finish)
            return
        self.busy = False
        self.check.configure(state="normal")
        self.run.configure(state="normal")
        self.source.configure(state="readonly")
        if target is None:
            self.report("Проверка COM без входа в базу", result)
            return
        if version != self.version:
            return
        if isinstance(result, str):
            self.status.configure(text="Не удалось прочитать данные.")
            self.report("Ошибка разбора формы", result)
            return
        self.target, self.rows = target, result
        self.show_rows()

    def show_rows(self, *_):
        self.table.delete(*self.table.get_children())
        self.details()
        if not self.rows:
            return
        for i, row in enumerate(self.rows):
            if row.matches(self.filter.get()):
                kind = ("Табличная часть" if row.field.section else "Реквизит") if row.field else "Нужен разбор"
                self.table.insert("", "end", iid=str(i), values=(row.title, row.form, row.path, kind))
        ids = self.table.get_children()
        if ids:
            self.table.selection_set(ids[0])
            self.table.focus(ids[0])
        hint = "Сверьте имя формы." if any(r.control for r in self.rows) else "Только метаданные. Привязки формы не найдены."
        if self.source.get() == DEMO:
            hint = "Демо. Попробуйте поиск по словам «Покупатель», «Количество», «Итого»."
        self.status.configure(text=f"{self.target.table}   •   Найдено {len(ids)} из {len(self.rows)}.   {hint}")

    def details(self, *_):
        selected = self.table.selection()
        self.query = text = info = ""
        if selected:
            row = self.rows[int(selected[0])]
            info = row.detail.splitlines()[0]
            if row.field:
                self.query = text = row.field.query(self.target)
                info += " Для &Ссылка выберите объект в консоли 1С."
            else:
                text = row.detail
        self.info.configure(text=info)
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.output.configure(state="disabled")
        self.copy.configure(state="normal" if self.query else "disabled", text="Копировать запрос")

    def report(self, title, text):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        output = ScrolledText(dialog, width=75, height=12, wrap="word", font=("Segoe UI", 10))
        output.pack(fill="both", expand=True, padx=12, pady=12)
        output.insert("1.0", text)
        output.configure(state="disabled")
        enable_editing(output)
        button = ttk.Button(dialog, text="Копировать текст", command=lambda: self.copy_text(text, button))
        button.pack(side="left", padx=12, pady=(0, 12))
        ttk.Button(dialog, text="Закрыть", command=dialog.destroy).pack(side="right", padx=12, pady=(0, 12))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        output.focus_set()

    def copy_text(self, text, button):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            button.configure(text="Буфер занят. Повторить")
        else:
            button.configure(text="Скопировано")

    def copy_query(self):
        self.copy_text(self.query, self.copy)


def main():
    root = tk.Tk()
    Window(root)
    root.mainloop()


if __name__ == "__main__":
    main()
