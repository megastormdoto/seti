import argparse
import ast
import csv
import os
import queue
import statistics
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk


BG = "#101820"
PANEL = "#17232e"
TEXT = "#eef5fa"
MUTED = "#a9becd"
ACCENT = "#6be1cf"

EXAMPLES = {
    "Поиск в DHT": ("src/dht/lookup.py", "iterative_find_node"),
    "Проверка NodeID": ("src/security/tls.py", "peer_node_id"),
    "Построение туннеля": ("src/main.py", "build_tunnel"),
    "Восстановление маршрута": ("src/main.py", "send_with_recovery"),
}


def code_example(project, label):
    filename, function = EXAMPLES[label]
    source = (project / filename).read_text(encoding="utf-8")
    node = next(
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function
    )
    lines = source.splitlines()[node.lineno - 1:node.end_lineno]
    return filename, "\n".join(f"{number:4}  {line}" for number, line in enumerate(lines, node.lineno))


def experiment_rows(project):
    def read(name):
        path = project / "results" / "network_measurements" / f"{name}.csv"
        with path.open(encoding="utf-8-sig", newline="") as file:
            return list(csv.DictReader(file))

    convergence, tunnels, messages = (read(name) for name in ("convergence", "tunnels", "messages"))
    for scheme in ("star", "ring"):
        cold = [row for row in convergence if row["scheme"] == scheme]
        routes = [row for row in tunnels if row["scheme"] == scheme]
        deliveries = [row for row in messages if row["scheme"] == scheme]
        for label, rows, flag, value, total in (
            ("Холодная сходимость", cold, "converged", "elapsed_ms", len({row["trial"] for row in cold})),
            ("Построение туннеля", routes, "built", "build_ms", len(routes)),
            ("Доставка по готовому маршруту", deliveries, "delivered", "duration_ms", len(deliveries)),
            ("Восстановление после отказа", routes, "recovered", "recovery_ms", len(routes)),
        ):
            samples = [float(row[value]) for row in rows if row[flag] == "True"]
            median = f"{statistics.median(samples):,.1f} мс".replace(",", " ") if samples else "—"
            yield scheme, label, f"{len(samples)} / {total}", median


class Demo:
    def __init__(self, root, project):
        self.root, self.project = root, project
        self.process = None
        self.events = queue.Queue()
        root.title("SETI · Демонстрация курсовой")
        root.geometry("1000x660")
        root.minsize(760, 510)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), background=BG, foreground=TEXT)
        style.configure("TNotebook", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 9), background=PANEL, foreground=MUTED)
        style.map("TNotebook.Tab", background=[("selected", ACCENT)], foreground=[("selected", BG)])
        style.configure("TButton", padding=(12, 7), background=PANEL, foreground=TEXT)
        style.map("TButton", background=[("active", "#264251")], foreground=[("disabled", MUTED)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=32)
        style.configure("Treeview.Heading", background=BG, foreground=ACCENT)

        shell = ttk.Frame(root, padding=24)
        shell.pack(fill="both", expand=True)
        tk.Label(shell, text="Защищённая P2P-сеть SETI", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 25)).pack(anchor="w")
        tk.Label(shell, text="Kademlia DHT · TLS 1.3 mTLS · сквозное шифрование",
                 bg=BG, fg=MUTED, font=("Segoe UI", 11)).pack(anchor="w", pady=(3, 18))
        tabs = ttk.Notebook(shell)
        tabs.pack(fill="both", expand=True)

        live = ttk.Frame(tabs, padding=14)
        code = ttk.Frame(tabs, padding=14)
        measures = ttk.Frame(tabs, padding=14)
        tabs.add(live, text="Живой запуск")
        tabs.add(code, text="Код")
        tabs.add(measures, text="Замеры")

        self.status = tk.StringVar(value="Выбери сценарий запуска.")
        actions = ttk.Frame(live)
        actions.pack(fill="x", pady=(0, 9))
        scenarios = (
            ("Показать работу туннеля", ["-s", "tests/test_node_acceptance.py", "-k", "tunnel_delivery"]),
            ("Запустить все тесты", []),
        )
        self.buttons = []
        for label, args in scenarios:
            button = ttk.Button(actions, text=label, command=lambda args=args: self.run(args))
            button.pack(side="left", padx=(0, 8))
            self.buttons.append(button)
        ttk.Label(live, textvariable=self.status, foreground=ACCENT).pack(anchor="w", pady=(0, 8))
        self.console = self.text_area(live, wrap="word")
        self.write(self.console, "Сценарий туннеля запускает локальные узлы, показывает доставку, "
                   "повтор сообщения и восстановление после остановки ретранслятора.\n")

        self.example = tk.StringVar(value=next(iter(EXAMPLES)))
        selector = ttk.Combobox(code, textvariable=self.example, values=list(EXAMPLES), state="readonly", width=33)
        selector.pack(anchor="w", pady=(0, 8))
        selector.bind("<<ComboboxSelected>>", self.show_example)
        self.filename = ttk.Label(code, foreground=ACCENT)
        self.filename.pack(anchor="w", pady=(0, 8))
        self.source = self.text_area(code)
        self.show_example()

        ttk.Label(measures, text="Сохранённые прогоны · 13 узлов на loopback").pack(anchor="w", pady=(0, 12))
        table = ttk.Treeview(measures, columns=("scheme", "metric", "success", "median"), show="headings", height=8)
        self.table = table
        for name, title, width in (
            ("scheme", "Схема", 75), ("metric", "Сценарий", 320),
            ("success", "Успешно", 110), ("median", "Медиана", 130),
        ):
            table.heading(name, text=title)
            table.column(name, width=width, anchor="w", stretch=name == "metric")
        table.pack(fill="x")
        for row in experiment_rows(project):
            table.insert("", "end", values=row)
        ttk.Label(measures, text="Задержка доставки включает установление межузловых TLS-соединений.",
                  foreground=MUTED, wraplength=660).pack(anchor="w", pady=(12, 0))
        root.after(60, self.poll)

    def text_area(self, parent, wrap="none"):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        area = tk.Text(frame, bg=PANEL, fg=TEXT, font=("Consolas", 11), wrap=wrap,
                       relief="flat", padx=12, pady=10, state="disabled", height=8)
        scrollbar = ttk.Scrollbar(frame, command=area.yview)
        area.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        if wrap == "none":
            horizontal = ttk.Scrollbar(frame, orient="horizontal", command=area.xview)
            area.configure(xscrollcommand=horizontal.set)
            horizontal.pack(side="bottom", fill="x")
        area.pack(side="left", fill="both", expand=True)
        return area

    @staticmethod
    def write(area, text, replace=False):
        area.configure(state="normal")
        if replace:
            area.delete("1.0", "end")
        area.insert("end", text)
        area.see("1.0" if replace else "end")
        area.configure(state="disabled")

    def show_example(self, _event=None):
        filename, source = code_example(self.project, self.example.get())
        self.filename.configure(text=filename)
        self.write(self.source, source, replace=True)

    def run(self, args):
        command = [sys.executable, "-u", "-m", "pytest", "-q", "--color=no", "-p", "no:cacheprovider", *args]
        self.write(self.console, "python " + " ".join(command[1:]) + "\n\n", replace=True)
        try:
            self.process = subprocess.Popen(
                command, cwd=self.project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            self.status.set(f"Ошибка запуска · {error}")
            return
        for button in self.buttons:
            button.state(["disabled"])
        self.status.set("Выполняется…")
        threading.Thread(target=self.collect, args=(self.process,), daemon=True).start()

    def collect(self, process):
        with process.stdout:
            for line in process.stdout:
                self.events.put(line)
        self.events.put(process.wait())

    def poll(self):
        lines = []
        while not self.events.empty():
            event = self.events.get_nowait()
            if isinstance(event, int):
                self.process = None
                self.status.set("Тесты прошли" if event == 0 else f"Запуск завершился с кодом {event}")
                for button in self.buttons:
                    button.state(["!disabled"])
            else:
                lines.append(event)
        if lines:
            self.write(self.console, "".join(lines))
        self.root.after(60, self.poll)

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="Локальная демонстрация сети SETI")
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    project = parser.parse_args().project.resolve()
    root = tk.Tk()
    Demo(root, project)
    root.mainloop()


if __name__ == "__main__":
    main()
