from __future__ import annotations

import os
import shutil
import subprocess
import threading
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
DEFAULT_ROOT = APP_DIR / "research_data" / "ticks"

# IDs from dukascopy-node's instrument catalogue. Earliest dates below are used only
# to prevent requesting periods the catalogue itself says do not exist.
INSTRUMENTS = {
    "EURUSD": ("eurusd", "1973-03-01"),
    "GBPUSD": ("gbpusd", "1986-02-10"),
    "USDJPY": ("usdjpy", "1986-02-10"),
    "GOLD": ("xauusd", "1999-06-03"),
    "US500": ("usa500idxusd", "1980-01-02"),
    "US100": ("usatechidxusd", "1990-11-07"),
    "DE40": ("deuidxeur", "2013-01-01"),
}


def _parse(d: str) -> date:
    return datetime.strptime(d.strip(), "%Y-%m-%d").date()


def _year_chunks(start: date, end: date):
    cur = start
    while cur < end:
        nxt = date(cur.year + 1, 1, 1)
        if nxt <= cur:
            break
        chunk_end = min(end, nxt)
        yield cur, chunk_end
        cur = chunk_end


class Downloader(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TechnoInvest Research — Tick Downloader")
        self.geometry("840x650")
        self.minsize(720, 560)
        self.vars = {s: tk.BooleanVar(value=True) for s in INSTRUMENTS}
        self.out = tk.StringVar(value=str(DEFAULT_ROOT))
        self.start = tk.StringVar(value="2006-08-14")
        self.end = tk.StringVar(value="2026-08-14")
        self.running = False
        self._build()

    def _build(self):
        f=ttk.Frame(self,padding=12); f.pack(fill="both",expand=True)
        ttk.Label(f,text="20Y BID/ASK TICK DATA — RESEARCH ONLY",font=("Segoe UI",15,"bold")).pack(anchor="w")
        ttk.Label(f,text=("Загрузчик вызывает сторонний open-source CLI dukascopy-node через npx. Нужен Node.js 18+. "
                          "Данные сохраняются по годам, чтобы загрузку можно было продолжить после остановки. "
                          "Размер полной выборки может быть очень большим."),wraplength=800,justify="left").pack(anchor="w",pady=(4,10))
        dates=ttk.Frame(f); dates.pack(fill="x")
        ttk.Label(dates,text="Start YYYY-MM-DD").pack(side="left"); ttk.Entry(dates,textvariable=self.start,width=13).pack(side="left",padx=5)
        ttk.Label(dates,text="End").pack(side="left",padx=(12,0)); ttk.Entry(dates,textvariable=self.end,width=13).pack(side="left",padx=5)
        ttk.Button(dates,text="Папка...",command=self.choose).pack(side="right")
        ttk.Entry(f,textvariable=self.out).pack(fill="x",pady=(6,10))
        inst=ttk.LabelFrame(f,text="Инструменты",padding=8); inst.pack(fill="x")
        for i,(sym,(did,earliest)) in enumerate(INSTRUMENTS.items()):
            ttk.Checkbutton(inst,text=f"{sym}   [{did}]   earliest: {earliest}",variable=self.vars[sym]).grid(row=i//2,column=i%2,sticky="w",padx=8,pady=3)
        tk.Label(f,text="DE40: в каталоге dukascopy-node tick history начинается с 2013-01-01; для полноценного 20-летнего DE40 нужен другой исторический источник.",fg="#a94442",wraplength=800,justify="left").pack(anchor="w",pady=(8,4))
        btn=ttk.Frame(f); btn.pack(fill="x",pady=6)
        ttk.Button(btn,text="Проверить Node / npx",command=self.check).pack(side="left")
        self.go=ttk.Button(btn,text="НАЧАТЬ ЗАГРУЗКУ",command=self.run); self.go.pack(side="left",padx=8)
        self.text=tk.Text(f,height=18,wrap="word"); self.text.pack(fill="both",expand=True,pady=(4,0))

    def log(self,msg):
        self.after(0,lambda:(self.text.insert("end",msg+"\n"),self.text.see("end")))

    def choose(self):
        p=filedialog.askdirectory(initialdir=self.out.get() or str(DEFAULT_ROOT))
        if p:self.out.set(p)

    def check(self):
        npx=shutil.which("npx")
        if not npx:
            messagebox.showerror("Node.js","npx не найден. Установите Node.js 18+ и перезапустите программу.")
            return
        try:
            v=subprocess.check_output([npx,"--version"],text=True,timeout=10).strip()
            messagebox.showinfo("npx",f"npx найден: {v}")
        except Exception as e: messagebox.showerror("npx",str(e))

    def run(self):
        if self.running:return
        try:
            st=_parse(self.start.get()); en=_parse(self.end.get())
            if en<=st:raise ValueError("End должен быть позже Start")
        except Exception as e:
            messagebox.showerror("Даты",str(e));return
        syms=[s for s,v in self.vars.items() if v.get()]
        if not syms:
            messagebox.showinfo("Инструменты","Выберите хотя бы один инструмент.");return
        if not shutil.which("npx"):
            messagebox.showerror("Node.js","npx не найден. Установите Node.js 18+.");return
        root=Path(self.out.get());root.mkdir(parents=True,exist_ok=True)
        self.running=True;self.go.config(state="disabled")
        threading.Thread(target=self._worker,args=(root,st,en,syms),daemon=True).start()

    def _worker(self,root:Path,start:date,end:date,syms):
        npx=shutil.which("npx") or "npx"
        try:
            for sym in syms:
                did,earliest_s=INSTRUMENTS[sym]; earliest=_parse(earliest_s)
                st=max(start,earliest)
                if st>=end:
                    self.log(f"{sym}: пропущен — выбранный диапазон раньше доступной истории")
                    continue
                dest=root/sym;dest.mkdir(parents=True,exist_ok=True)
                self.log(f"=== {sym}: {st} -> {end} ===")
                for a,b in _year_chunks(st,end):
                    fname=f"{sym}_{a.isoformat()}_{b.isoformat()}.csv"
                    expected=dest/fname
                    if expected.exists() and expected.stat().st_size>100:
                        self.log(f"SKIP {fname} (already exists)");continue
                    cmd=[npx,"--yes","dukascopy-node","-i",did,"-from",a.isoformat(),"-to",b.isoformat(),"-t","tick","-f","csv",
                         "-dir",str(dest),"-fn",fname,"-bs","10","-bp","800","-ch","-r","3","-fr"]
                    self.log("RUN " + " ".join(cmd))
                    proc=subprocess.run(cmd,cwd=str(root),capture_output=True,text=True)
                    if proc.stdout.strip():self.log(proc.stdout.strip()[-2000:])
                    if proc.returncode!=0:
                        self.log("ERROR: "+proc.stderr.strip()[-3000:])
                        raise RuntimeError(f"Download failed for {sym} {a}..{b}")
            self.log("\nГОТОВО. Теперь откройте Research Lab и укажите папку research_data/ticks.")
            self.after(0,lambda:messagebox.showinfo("Tick data","Загрузка завершена."))
        except Exception as e:
            self.log(f"FAILED: {e}")
            self.after(0,lambda:messagebox.showerror("Tick downloader",str(e)))
        finally:
            self.running=False;self.after(0,lambda:self.go.config(state="normal"))

if __name__=="__main__":
    Downloader().mainloop()
