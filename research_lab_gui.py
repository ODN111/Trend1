from __future__ import annotations

import json
import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from research_engine import discover_tick_files, run_tick_backtest, save_research_result
from research_optimizer import export_best_tialgo, optimize
from algorithm_packages import AlgorithmLibrary
from settings import load_settings

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
DEFAULT_DATA = APP_DIR / "research_data" / "ticks"
DEFAULT_RESULTS = APP_DIR / "research_data" / "results"


class ResearchLab(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TechnoInvest Trading Lab 8.0 — Research 20Y / Luiza")
        self.geometry("980x760")
        self.minsize(820, 620)
        self.s = load_settings()
        self.running=False
        self.data_dir=tk.StringVar(value=str(DEFAULT_DATA))
        self.symbol=tk.StringVar(value="EURUSD")
        self.strategy=tk.StringVar(value="SMART_MONEY")
        self.tf=tk.StringVar(value="M15")
        self.trials=tk.IntVar(value=60)
        self.top_tick=tk.IntVar(value=5)
        self._build()

    def _build(self):
        f=ttk.Frame(self,padding=12);f.pack(fill="both",expand=True)
        ttk.Label(f,text="RESEARCH 20Y / TICK EXECUTION",font=("Segoe UI",16,"bold")).grid(row=0,column=0,columnspan=6,sticky="w")
        ttk.Label(f,text="by from Herman Batts",foreground="#a57c2c").grid(row=1,column=0,columnspan=6,sticky="w")
        note=("Данные считываются потоково из CSV Bid/Ask ticks. Сначала из тиков строятся свечи, затем стратегия генерирует сигналы "
              "без future HTF context, после чего Entry/SL/TP проверяются вторым проходом по реальному порядку тиков. "
              "Оптимизатор ищет устойчивые параметры train/validation и tick-проверяет лучшие кандидаты на out-of-sample.")
        ttk.Label(f,text=note,wraplength=920,justify="left").grid(row=2,column=0,columnspan=6,sticky="ew",pady=(5,10))

        ttk.Label(f,text="Data folder").grid(row=3,column=0,sticky="w")
        ttk.Entry(f,textvariable=self.data_dir).grid(row=3,column=1,columnspan=4,sticky="ew",padx=5)
        ttk.Button(f,text="...",command=self.choose).grid(row=3,column=5)
        ttk.Label(f,text="Instrument").grid(row=4,column=0,sticky="w",pady=5)
        ttk.Combobox(f,textvariable=self.symbol,values=["US100","US500","EURUSD","GBPUSD","USDJPY","DE40","GOLD"],state="readonly",width=12).grid(row=4,column=1,sticky="w")
        ttk.Label(f,text="Strategy").grid(row=4,column=2,sticky="e")
        ttk.Combobox(f,textvariable=self.strategy,values=["SMART_MONEY","OLD_MONEY","GRID_MARTINGALE","HERMAN_RECOVERY","LUIZA"],state="readonly",width=18).grid(row=4,column=3,sticky="w",padx=5)
        ttk.Label(f,text="Execution TF").grid(row=4,column=4,sticky="e")
        ttk.Combobox(f,textvariable=self.tf,values=["M5","M15","M30","H1"],state="readonly",width=8).grid(row=4,column=5,sticky="w")

        controls=ttk.Frame(f);controls.grid(row=5,column=0,columnspan=6,sticky="ew",pady=(8,6))
        ttk.Button(controls,text="1. ТОЧНЫЙ TICK BACKTEST",command=self.backtest).pack(side="left",padx=(0,6))
        ttk.Label(controls,text="Trials").pack(side="left",padx=(10,3));ttk.Spinbox(controls,from_=5,to=500,textvariable=self.trials,width=6).pack(side="left")
        ttk.Label(controls,text="Top tick").pack(side="left",padx=(10,3));ttk.Spinbox(controls,from_=1,to=20,textvariable=self.top_tick,width=5).pack(side="left")
        ttk.Button(controls,text="2. WALK-FORWARD OPTIMIZE",command=self.optimize).pack(side="left",padx=8)
        ttk.Button(controls,text="Папка результатов",command=self.open_results).pack(side="right")

        self.progress=ttk.Progressbar(f,mode="determinate",maximum=100);self.progress.grid(row=6,column=0,columnspan=6,sticky="ew",pady=4)
        self.log=tk.Text(f,bg="#0b1d2f",fg="#e8eef5",insertbackground="white",wrap="word",font=("Consolas",9));self.log.grid(row=7,column=0,columnspan=6,sticky="nsew")
        vs=ttk.Scrollbar(f,orient="vertical",command=self.log.yview);vs.grid(row=7,column=6,sticky="ns");self.log.configure(yscrollcommand=vs.set)
        for c in range(1,5):f.grid_columnconfigure(c,weight=1)
        f.grid_rowconfigure(7,weight=1)
        tk.Label(f,text="Historical results are research evidence, not a guarantee. Before REAL: forward-test on TechnoInvest DEMO and calibrate commissions/swap/slippage.",fg="#a94442",wraplength=920,justify="left").grid(row=8,column=0,columnspan=6,sticky="ew",pady=(6,0))

    def choose(self):
        p=filedialog.askdirectory(initialdir=self.data_dir.get() or str(DEFAULT_DATA))
        if p:self.data_dir.set(p)

    def open_results(self):
        DEFAULT_RESULTS.mkdir(parents=True,exist_ok=True)
        try: os.startfile(str(DEFAULT_RESULTS))
        except Exception as e: messagebox.showerror("Results",str(e))

    def write(self,msg):
        self.after(0,lambda:(self.log.insert("end",str(msg)+"\n"),self.log.see("end")))

    def files(self):
        rows=discover_tick_files(self.data_dir.get(),self.symbol.get())
        if not rows: raise FileNotFoundError(f"Не найдены CSV tick files для {self.symbol.get()} в {self.data_dir.get()}")
        return rows

    def _start(self,fn):
        if self.running:return
        self.running=True;self.progress["value"]=0
        def work():
            try:fn()
            except Exception as e:
                self.write("ERROR: "+repr(e));self.after(0,lambda:messagebox.showerror("Research",str(e)))
            finally:self.running=False
        threading.Thread(target=work,daemon=True).start()

    def backtest(self):
        def job():
            files=self.files();self.write(f"Files: {len(files)}")
            self.write(f"Running exact tick backtest: {self.symbol.get()} {self.strategy.get()} {self.tf.get()}")
            result=run_tick_backtest(files,self.symbol.get(),self.strategy.get(),self.s,self.tf.get())
            root=save_research_result(result,DEFAULT_RESULTS)
            m=result.metrics
            self.write(f"Trades={m.trades} WinRate={m.win_rate:.2f}% Expectancy={m.expectancy_r:.3f}R PF={m.profit_factor:.3f} Net={m.net_r:.2f}R MaxDD={m.max_drawdown_r:.2f}R")
            self.write(f"Ticks read={result.ticks_seen:,} Bars={result.bars:,} Signals={result.candidate_signals:,}")
            self.write(f"Saved: {root}")
            self.after(0,lambda:self.progress.configure(value=100))
        self._start(job)

    def optimize(self):
        def job():
            files=self.files();trials=max(5,int(self.trials.get()));top=max(1,int(self.top_tick.get()))
            self.write(f"Optimization: {self.symbol.get()} {self.strategy.get()} {self.tf.get()} trials={trials} top_tick={top}")
            def prog(i,n,score):
                self.after(0,lambda:self.progress.configure(value=100*i/max(1,n)))
                if i==1 or i%max(1,n//10)==0:self.write(f"screen {i}/{n}, current score={score:.2f}")
            rows,meta=optimize(files,self.symbol.get(),self.strategy.get(),self.s,self.tf.get(),trials,top,progress=prog)
            if not rows:raise RuntimeError("No candidates")
            best=rows[0]
            outdir=DEFAULT_RESULTS/f"OPT_{self.symbol.get()}_{self.strategy.get()}_{self.tf.get()}"
            outdir.mkdir(parents=True,exist_ok=True)
            summary={"meta":meta,"candidates":[{
                "rank_score":r.rank_score,"settings":r.settings,"train":r.train.__dict__,"validation":r.validation.__dict__,
                "test_bar":r.test_bar.__dict__,"test_tick":r.test_tick.__dict__ if r.test_tick else None
            } for r in rows[:20]]}
            (outdir/"optimization.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
            algo=export_best_tialgo(best,self.symbol.get(),self.strategy.get(),self.tf.get(),meta,outdir/f"BEST_{self.symbol.get()}_{self.strategy.get()}_{self.tf.get()}.tialgo")
            try:
                installed, ignored = AlgorithmLibrary().install(algo)
                self.write(f"Installed into Strategy Genome library: {installed.name} ({installed.package_id})")
                if ignored:
                    self.write("Package ignored protected keys: " + ", ".join(ignored))
            except Exception as exc:
                self.write(f"Library auto-install warning: {exc}")
            self.write(f"BEST score={best.rank_score:.2f}")
            self.write(f"train E={best.train.expectancy_r:.3f}R PF={best.train.profit_factor:.2f} DD={best.train.max_drawdown_r:.2f}R n={best.train.trades}")
            self.write(f"valid E={best.validation.expectancy_r:.3f}R PF={best.validation.profit_factor:.2f} DD={best.validation.max_drawdown_r:.2f}R n={best.validation.trades}")
            if best.test_tick:self.write(f"OOS TICK E={best.test_tick.expectancy_r:.3f}R PF={best.test_tick.profit_factor:.2f} DD={best.test_tick.max_drawdown_r:.2f}R n={best.test_tick.trades}")
            self.write(f"Exported algorithm: {algo}")
            self.after(0,lambda:self.progress.configure(value=100))
        self._start(job)

if __name__=="__main__":ResearchLab().mainloop()
