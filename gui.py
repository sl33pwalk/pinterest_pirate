"""
Pinterest Parser — GUI (tkinter, no extra dependencies).
Run:  python gui.py
"""

import asyncio
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from pathlib import Path

from database import Database
from parser import PinterestScraper


# ─────────────────────────────────────────────────────────────
#  Async bridge — run coroutines from tkinter's sync callbacks
# ─────────────────────────────────────────────────────────────

class AsyncRunner:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        self.loop.run_forever()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


# ─────────────────────────────────────────────────────────────
#  Main GUI
# ─────────────────────────────────────────────────────────────

class App(tk.Tk):
    ACCENT = "#e60023"          # Pinterest red
    BG     = "#1a1a1a"
    BG2    = "#242424"
    FG     = "#f0f0f0"
    FG2    = "#aaaaaa"
    FONT_H = ("Segoe UI", 14, "bold")
    FONT   = ("Segoe UI", 10)
    FONT_S = ("Segoe UI", 9)
    MONO   = ("Consolas", 9)

    def __init__(self):
        super().__init__()
        self.title("Pinterest Parser")
        self.configure(bg=self.BG)
        self.resizable(True, True)
        self.minsize(700, 580)

        self.db = Database()
        self.runner = AsyncRunner()
        self.current_future = None
        self._stop_event = threading.Event()

        self._build_ui()
        self._update_db_label()

    # ── UI Construction ─────────────────────────────────────

    def _build_ui(self):
        # ── Header
        hdr = tk.Frame(self, bg=self.ACCENT, pady=10)
        hdr.pack(fill="x")
        tk.Label(
            hdr, text="📌  Pinterest Parser",
            font=("Segoe UI", 16, "bold"),
            bg=self.ACCENT, fg="white"
        ).pack(side="left", padx=16)

        self.db_label = tk.Label(
            hdr, text="", font=self.FONT_S,
            bg=self.ACCENT, fg="#ffcccc"
        )
        self.db_label.pack(side="right", padx=16)

        # ── Session row
        sess_frame = tk.Frame(self, bg=self.BG2, pady=6, padx=12)
        sess_frame.pack(fill="x", pady=(0, 2))

        self.sess_label = tk.Label(
            sess_frame, text="", font=self.FONT_S,
            bg=self.BG2, fg=self.FG2, anchor="w"
        )
        self.sess_label.pack(side="left", fill="x", expand=True)
        self._refresh_sess_label()

        tk.Button(
            sess_frame, text="🔑 Войти / обновить сессию",
            font=self.FONT_S, bg="#333", fg=self.FG,
            relief="flat", padx=8, pady=3,
            cursor="hand2",
            command=self._do_login,
        ).pack(side="right")

        # ── Mode tabs
        nb = ttk.Notebook(self)
        nb.pack(fill="x", padx=12, pady=8)
        style = ttk.Style()
        style.theme_use("default")
        style.configure(
            "TNotebook", background=self.BG, borderwidth=0
        )
        style.configure(
            "TNotebook.Tab",
            background=self.BG2, foreground=self.FG,
            padding=[14, 6], font=self.FONT
        )
        style.map("TNotebook.Tab", background=[("selected", self.ACCENT)], foreground=[("selected", "white")])

        # Tab 1: Search
        tab_search = tk.Frame(nb, bg=self.BG, pady=10, padx=12)
        nb.add(tab_search, text="🔍  По запросу")

        tk.Label(tab_search, text="Поисковый запрос:", font=self.FONT, bg=self.BG, fg=self.FG2).pack(anchor="w")
        self.search_entry = tk.Entry(
            tab_search, font=("Segoe UI", 12),
            bg=self.BG2, fg=self.FG, insertbackground=self.FG,
            relief="flat", bd=6,
        )
        self.search_entry.pack(fill="x", pady=(2, 0))
        self.search_entry.insert(0, "милые котики")
        self.search_entry.bind("<FocusIn>", lambda e: self.search_entry.selection_range(0, "end"))

        # Tab 2: Pin URL
        tab_pin = tk.Frame(nb, bg=self.BG, pady=10, padx=12)
        nb.add(tab_pin, text="📌  По ссылке на пин")

        tk.Label(tab_pin, text="URL пина:", font=self.FONT, bg=self.BG, fg=self.FG2).pack(anchor="w")
        self.pin_entry = tk.Entry(
            tab_pin, font=("Segoe UI", 12),
            bg=self.BG2, fg=self.FG, insertbackground=self.FG,
            relief="flat", bd=6,
        )
        self.pin_entry.pack(fill="x", pady=(2, 0))
        self.pin_entry.insert(0, "https://www.pinterest.com/pin/...")
        self.pin_entry.bind("<FocusIn>", lambda e: self.pin_entry.selection_range(0, "end"))

        self.nb = nb  # save ref

        # ── Options row
        opt_frame = tk.Frame(self, bg=self.BG, padx=12)
        opt_frame.pack(fill="x")

        tk.Label(opt_frame, text="Количество:", font=self.FONT, bg=self.BG, fg=self.FG2).pack(side="left")
        self.count_var = tk.IntVar(value=300)
        count_spin = tk.Spinbox(
            opt_frame, from_=10, to=1000, increment=10,
            textvariable=self.count_var, width=6,
            font=self.FONT, bg=self.BG2, fg=self.FG,
            buttonbackground=self.BG2, relief="flat",
        )
        count_spin.pack(side="left", padx=(4, 20))

        self.headless_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opt_frame, text="Скрытый браузер (headless)",
            variable=self.headless_var,
            font=self.FONT_S, bg=self.BG, fg=self.FG2,
            selectcolor=self.BG2, activebackground=self.BG,
            activeforeground=self.FG,
        ).pack(side="left")

        # ── Action buttons
        btn_frame = tk.Frame(self, bg=self.BG, padx=12, pady=10)
        btn_frame.pack(fill="x")

        self.run_btn = tk.Button(
            btn_frame, text="▶  Запустить",
            font=("Segoe UI", 11, "bold"),
            bg=self.ACCENT, fg="white",
            relief="flat", padx=20, pady=8,
            cursor="hand2",
            command=self._start,
        )
        self.run_btn.pack(side="left")

        self.stop_btn = tk.Button(
            btn_frame, text="■  Стоп",
            font=self.FONT, bg="#555", fg=self.FG,
            relief="flat", padx=14, pady=8,
            cursor="hand2", state="disabled",
            command=self._stop,
        )
        self.stop_btn.pack(side="left", padx=8)

        self.open_btn = tk.Button(
            btn_frame, text="📂  Открыть папку",
            font=self.FONT_S, bg=self.BG2, fg=self.FG,
            relief="flat", padx=12, pady=8,
            cursor="hand2",
            command=self._open_downloads,
        )
        self.open_btn.pack(side="right")

        # ── Progress
        prog_frame = tk.Frame(self, bg=self.BG, padx=12)
        prog_frame.pack(fill="x")

        self.prog_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(
            prog_frame, variable=self.prog_var,
            maximum=100, mode="determinate",
            style="Accent.Horizontal.TProgressbar",
        )
        style.configure(
            "Accent.Horizontal.TProgressbar",
            troughcolor=self.BG2,
            background=self.ACCENT,
            thickness=8,
        )
        self.progress_bar.pack(fill="x", pady=(0, 4))

        self.prog_label = tk.Label(
            prog_frame, text="", font=self.FONT_S,
            bg=self.BG, fg=self.FG2, anchor="w"
        )
        self.prog_label.pack(anchor="w")

        # ── Log
        log_frame = tk.Frame(self, bg=self.BG, padx=12)
        log_frame.pack(fill="both", expand=True, pady=(4, 12))

        tk.Label(log_frame, text="Лог:", font=self.FONT_S, bg=self.BG, fg=self.FG2, anchor="w").pack(anchor="w")
        self.log_box = scrolledtext.ScrolledText(
            log_frame, font=self.MONO, height=10,
            bg=self.BG2, fg="#cccccc", insertbackground=self.FG,
            relief="flat", bd=4, state="disabled",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)
        self.log_box.tag_config("err", foreground="#ff6b6b")
        self.log_box.tag_config("ok",  foreground="#69db7c")
        self.log_box.tag_config("dim", foreground="#888888")

    # ── Helpers ─────────────────────────────────────────────

    def _refresh_sess_label(self):
        path = Path(__file__).parent / "session.json"
        if path.exists():
            import time as _time
            mtime = _time.strftime("%d.%m.%Y %H:%M", _time.localtime(path.stat().st_mtime))
            self.sess_label.config(text=f"✅ Сессия сохранена ({mtime})", fg="#69db7c")
        else:
            self.sess_label.config(text="⚠️  Сессия не найдена — войдите для лучших результатов", fg="#ffcc00")

    def _update_db_label(self):
        n = self.db.total_count()
        self.db_label.config(text=f"БД: {n} изображений")
        self.after(5000, self._update_db_label)

    def _log(self, msg: str):
        def _insert():
            self.log_box.config(state="normal")
            tag = None
            if "⚠️" in msg or "❌" in msg or "Ошибка" in msg:
                tag = "err"
            elif "✅" in msg or "🎉" in msg:
                tag = "ok"
            elif "⏭" in msg or "Дубль" in msg:
                tag = "dim"
            self.log_box.insert("end", msg + "\n", tag or "")
            self.log_box.see("end")
            self.log_box.config(state="disabled")
        self.after(0, _insert)

    def _set_progress(self, current: int, total: int):
        pct = (current / total * 100) if total else 0
        def _upd():
            self.prog_var.set(pct)
            self.prog_label.config(text=f"{current} / {total}  ({pct:.0f}%)")
        self.after(0, _upd)

    def _set_running(self, running: bool):
        def _upd():
            if running:
                self.run_btn.config(state="disabled", bg="#555")
                self.stop_btn.config(state="normal")
            else:
                self.run_btn.config(state="normal", bg=self.ACCENT)
                self.stop_btn.config(state="disabled")
            self._refresh_sess_label()
            self._update_db_label()
        self.after(0, _upd)

    # ── Actions ─────────────────────────────────────────────

    def _do_login(self):
        self._log("🌐 Открываем браузер для входа...")
        scraper = PinterestScraper(
            db=self.db, log=self._log, progress=self._set_progress, headless=False
        )
        def _run():
            self._set_running(True)
            asyncio.run(scraper.login_interactive())
            self._set_running(False)
            self.after(0, self._refresh_sess_label)
            self._log("✅ Вход выполнен, сессия сохранена!")
        threading.Thread(target=_run, daemon=True).start()

    def _start(self):
        tab = self.nb.index("current")
        target = self.count_var.get()
        headless = self.headless_var.get()

        if tab == 0:
            query = self.search_entry.get().strip()
            if not query:
                messagebox.showerror("Ошибка", "Введите поисковый запрос")
                return
            self._log(f"\n{'─'*50}")
            self._log(f"🔍 Запуск поиска: «{query}», цель: {target} фото")
            self._run_task("search", query=query, target=target, headless=headless)
        else:
            url = self.pin_entry.get().strip()
            if not url or "pinterest.com" not in url:
                messagebox.showerror("Ошибка", "Введите корректную ссылку на пин Pinterest")
                return
            self._log(f"\n{'─'*50}")
            self._log(f"📌 Запуск парсинга пина, цель: {target} фото")
            self._run_task("pin", url=url, target=target, headless=headless)

    def _run_task(self, mode: str, target: int, headless: bool, **kwargs):
        self._stop_event.clear()
        self._set_running(True)
        self.prog_var.set(0)
        self.prog_label.config(text="")

        scraper = PinterestScraper(
            db=self.db,
            log=self._log,
            progress=self._set_progress,
            headless=headless,
        )

        async def _coro():
            if mode == "search":
                path = await scraper.run_search(
                    query=kwargs["query"],
                    target=target,
                    stop_event=self._stop_event,
                )
            else:
                path = await scraper.run_pin(
                    pin_url=kwargs["url"],
                    target=target,
                    stop_event=self._stop_event,
                )
            self.after(0, lambda: self._on_done(path))

        future = self.runner.submit(_coro())
        self.current_future = future

    def _on_done(self, folder_path: str):
        self._set_running(False)
        self._log(f"📂 Файлы в папке: {folder_path}")

    def _stop(self):
        self._stop_event.set()
        self._log("⏹  Остановка после текущей операции...")
        self._set_running(False)

    def _open_downloads(self):
        folder = Path(__file__).parent / "downloads"
        folder.mkdir(exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(folder))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])

    def on_close(self):
        self.db.close()
        self.destroy()


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = App()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()
