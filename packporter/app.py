"""The PackPorter window."""
import ctypes
import queue
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, ttk

from PIL import ImageTk
from tkinterdnd2 import DND_FILES, TkinterDnD

from . import game_jar
from .converter import Job, collect, convert
from .port import PackError

BACK, PANEL, LINE, TEXT, DIM, ACCENT, BAD = "#17191c", "#202327", "#3a3f46", "#eceef0", "#9aa1a9", "#7cc04b", "#f0776c"
ICON = Path(__file__).resolve().parent.parent / "data" / "icon.ico"
INTRO = "Drop a 1.8 to 1.12 texture pack above.\n\nThe original file is never changed. You get a new .zip next to it, ready for the resourcepacks folder."


class App:
    def __init__(self, paths):
        self.root = TkinterDnD.Tk()
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.jobs, self.folder, self.jar, self.photo = {}, None, None, None
        self.waiting, self.events = queue.Queue(), queue.Queue()

        self.root.title(f"PackPorter - 1.8.9 to {game_jar.VERSION}")
        self.root.iconbitmap(default=ICON)
        self.root.configure(bg=BACK)
        self.root.geometry(f"{self.px(960)}x{self.px(680)}")
        self.root.minsize(self.px(820), self.px(560))
        self.style()
        self.build()

        self.add(paths)
        threading.Thread(target=self.work, daemon=True).start()
        self.root.after(50, self.drain)

    def px(self, value):
        return round(value * self.scale)

    # --- layout

    def style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, borderwidth=0, rowheight=self.px(30), font=("Segoe UI", 10))
        style.map("Treeview", background=[("selected", LINE)], foreground=[("selected", TEXT)])
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": True, "sticky": "nswe"})]})])
        style.configure("Vertical.TScrollbar", background=LINE, troughcolor=PANEL, bordercolor=PANEL, lightcolor=LINE, darkcolor=LINE, gripcount=0)
        style.map("Vertical.TScrollbar", **{key: [("disabled", PANEL)] for key in ("background", "lightcolor", "darkcolor")})

    def build(self):
        pad = self.px(16)
        self.drop = tk.Canvas(self.root, height=self.px(110), bg=BACK, highlightthickness=0, cursor="hand2")
        self.drop.pack(fill="x", padx=pad, pady=(pad, 0))
        self.drop.bind("<Configure>", lambda _: self.draw_drop(LINE))
        self.drop.bind("<Button-1>", lambda _: self.browse())
        self.root.drop_target_register(DND_FILES)
        self.root.dnd_bind("<<DropEnter>>", lambda event: self.hover(event, ACCENT))
        self.root.dnd_bind("<<DropLeave>>", lambda event: self.hover(event, LINE))
        self.root.dnd_bind("<<Drop>>", self.dropped)

        footer = tk.Frame(self.root, bg=BACK)
        footer.pack(side="bottom", fill="x", padx=pad, pady=pad)
        self.folder_label = self.label(footer, "Saving next to the original", DIM)
        self.folder_label.pack(side="left")
        self.button(footer, "Change folder", self.choose_folder).pack(side="left", padx=self.px(10))
        self.open_button = self.button(footer, "Show converted pack", self.show_output)
        self.game_button = self.button(footer, "", self.download, ACCENT)

        body = tk.Frame(self.root, bg=BACK)
        body.pack(fill="both", expand=True, padx=pad, pady=(pad, 0))
        self.list = ttk.Treeview(body, columns=("status",), show="tree", selectmode="browse")
        self.list.column("#0", width=self.px(200))
        self.list.column("status", width=self.px(90), anchor="e", stretch=False)
        self.list.tag_configure("done", foreground=ACCENT)
        self.list.tag_configure("failed", foreground=BAD)
        self.list.bind("<<TreeviewSelect>>", lambda _: self.show())
        self.list.pack(side="left", fill="y")

        side = tk.Frame(body, bg=PANEL)
        side.pack(side="left", fill="both", expand=True, padx=(pad, 0))
        self.picture = tk.Label(side, bg=PANEL)
        bar = ttk.Scrollbar(side)
        self.details = tk.Text(side, bg=PANEL, fg=TEXT, bd=0, highlightthickness=0, wrap="word", font=("Segoe UI", 10), padx=pad, pady=pad, yscrollcommand=bar.set)
        self.details.tag_configure("title", font=("Segoe UI", 11, "bold"), spacing1=self.px(8))
        self.details.tag_configure("dim", foreground=DIM)
        bar.configure(command=self.details.yview)
        bar.pack(side="right", fill="y")
        self.details.pack(side="bottom", fill="both", expand=True)
        self.write(INTRO)

    def label(self, parent, text, color):
        return tk.Label(parent, text=text, bg=BACK, fg=color, font=("Segoe UI", 10))

    def button(self, parent, text, command, color=PANEL):
        return tk.Button(
            parent, text=text, command=command, bg=color, fg=BACK if color == ACCENT else TEXT, activebackground=LINE, activeforeground=TEXT,
            relief="flat", bd=0, padx=self.px(12), pady=self.px(5), font=("Segoe UI", 10), cursor="hand2",
        )

    def draw_drop(self, color):
        w, h = self.drop.winfo_width(), self.drop.winfo_height()
        self.drop.delete("all")
        self.drop.create_rectangle(2, 2, w - 3, h - 3, outline=color, width=self.px(2), dash=(6, 4), fill=PANEL)
        self.drop.create_text(w / 2, h / 2 - self.px(12), text="Drop texture packs here", fill=TEXT, font=("Segoe UI", 15, "bold"))
        self.drop.create_text(w / 2, h / 2 + self.px(16), text="or click to choose .zip files. A whole folder of packs works too.", fill=DIM, font=("Segoe UI", 10))

    # --- user actions

    def hover(self, event, color):
        self.draw_drop(color)
        return event.action

    def dropped(self, event):
        self.draw_drop(LINE)
        self.add(self.root.tk.splitlist(event.data))
        return event.action

    def browse(self):
        self.add(filedialog.askopenfilenames(title="Choose texture packs", filetypes=[("Texture packs", "*.zip"), ("All files", "*.*")]))

    def choose_folder(self):
        chosen = filedialog.askdirectory(title="Where should converted packs go?", initialdir=game_jar.APPDATA / ".minecraft")
        self.folder = Path(chosen) if chosen else None
        self.folder_label.configure(text=f"Saving to {self.folder}" if chosen else "Saving next to the original")

    def show_output(self):
        job = self.selected()
        if job and job.output: ctypes.windll.shell32.ShellExecuteW(None, "open", "explorer.exe", f'/select,"{job.output}"', None, 1)

    def download(self):
        self.game_button.configure(state="disabled")
        self.waiting.put("download")

    def add(self, paths):
        for path in collect(paths):
            job = Job(path)
            row = self.list.insert("", "end", text=job.title, values=(job.status,))
            self.jobs[row] = job
            self.waiting.put((row, self.folder))
            if len(self.jobs) == 1: self.list.selection_set(row)

    # --- background thread: talks to the window only through self.events

    def work(self):
        self.jar = game_jar.find()
        held = []
        self.events.put(("game", None))
        while True:
            task = self.waiting.get()
            if task == "download": self.fetch_game()
            else: held.append(task)
            while self.jar and held: self.convert(*held.pop(0))

    def fetch_game(self):
        try:
            self.jar = game_jar.download(lambda done: self.events.put(("game", f"Downloading... {done:.0%}")))
            self.events.put(("game", None))
        except (OSError, ValueError, StopIteration) as e: self.events.put(("game", f"Download failed, try again ({e})"))

    def convert(self, row, folder):
        job = self.jobs[row]
        try:
            convert(job, self.jar, folder, lambda done: self.events.put(("status", row, f"{done:.0%}", "")))
            self.events.put(("status", row, "Done", "done"))
        except PackError as e: self.fail(row, job, str(e))
        except FileNotFoundError as e: self.fail(row, job, f"{e.filename} no longer exists.")
        except PermissionError as e: self.fail(row, job, f"Windows did not allow access to {e.filename}.")
        except Exception: self.fail(row, job, f"This pack broke the converter. Please report this:\n\n{traceback.format_exc()}")

    def fail(self, row, job, message):
        job.failed, job.details = True, message
        self.events.put(("status", row, "Failed", "failed"))

    # --- updates from the background thread

    def drain(self):
        while not self.events.empty():
            kind, *data = self.events.get()
            if kind == "game": self.show_game(*data)
            else: self.show_status(*data)
        self.root.after(50, self.drain)

    def show_game(self, message):
        if self.jar: return self.game_button.pack_forget()
        idle = message is None or message.startswith("Download failed")
        self.game_button.configure(text=message or f"Minecraft {game_jar.VERSION} not found: download it from Mojang (41 MB)", state="normal" if idle else "disabled")
        self.game_button.pack(side="right")

    def show_status(self, row, text, tag):
        self.jobs[row].status = text
        self.list.item(row, values=(text,), tags=(tag,))
        if tag and self.list.selection() == (row,): self.show()

    def selected(self):
        row = self.list.selection()
        return self.jobs[row[0]] if row else None

    def show(self):
        job = self.selected()
        self.picture.pack_forget()
        self.open_button.pack_forget()
        if job.picture:
            size = tuple(round(v * self.scale) for v in job.picture.size)
            self.photo = ImageTk.PhotoImage(job.picture.resize(size, 0))
            self.picture.configure(image=self.photo)
            self.picture.pack(before=self.details, side="top", pady=(self.px(16), 0))
            self.open_button.pack(side="right")
        self.write(job.details or "Waiting for its turn.")

    def write(self, text):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        for line in text.split("\n"):
            tag = "title" if line.startswith("## ") else "dim" if line.startswith("- ") else ""
            self.details.insert("end", line.removeprefix("## ") + "\n", tag)
        self.details.configure(state="disabled")

    def run(self):
        self.root.mainloop()


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    App(sys.argv[1:]).run()
