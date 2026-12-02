from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class ScrollableFrame(ttk.Frame):
    """Responsive scrollable frame.

    v5 deliberately does not bind/unbind the global mouse wheel on Enter/Leave.
    Instead it keeps a lightweight global dispatcher and scrolls only when the
    pointer is actually over this frame or one of its descendants. This avoids
    the v1/v2 class of wheel/trackpad bugs caused by nested widgets and unbind_all.
    """
    def __init__(self, parent, *, horizontal=False, padding=0, **kwargs):
        super().__init__(parent, **kwargs)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, background=self._bg(parent))
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.hbar = None
        self.horizontal = horizontal
        if horizontal:
            self.hbar = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
            self.canvas.configure(xscrollcommand=self.hbar.set)
            self.hbar.grid(row=1, column=0, sticky="ew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.inner = ttk.Frame(self.canvas, padding=padding)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._sync_scrollregion)
        self.canvas.bind("<Configure>", self._fit_width)
        self.bind_all("<MouseWheel>", self._wheel_dispatch, add="+")
        self.bind_all("<Shift-MouseWheel>", self._shift_wheel_dispatch, add="+")
        self.bind_all("<Button-4>", self._linux_up, add="+")
        self.bind_all("<Button-5>", self._linux_down, add="+")

    def _bg(self, parent):
        try:
            return parent.cget("background")
        except Exception:
            return "#071423"

    def _sync_scrollregion(self, _=None):
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=bbox)

    def _fit_width(self, event):
        # Normal laptop layouts should not need horizontal scrolling.
        if not self.horizontal:
            self.canvas.itemconfigure(self._window, width=max(1, event.width))
        else:
            self.canvas.itemconfigure(self._window, width=max(event.width, self.inner.winfo_reqwidth()))

    def _contains_pointer(self, event) -> bool:
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
            while widget is not None:
                if widget == self or widget == self.canvas or widget == self.inner:
                    return True
                parent_name = widget.winfo_parent()
                if not parent_name:
                    break
                widget = widget._nametowidget(parent_name)
        except Exception:
            return False
        return False

    def _wheel_dispatch(self, event):
        if not self._contains_pointer(event):
            return None
        delta = -1 if event.delta > 0 else 1
        raw_steps = abs(int(event.delta / 120)) if event.delta else 1
        steps = max(1, min(5, raw_steps or 1))
        self.canvas.yview_scroll(delta * steps, "units")
        return "break"

    def _shift_wheel_dispatch(self, event):
        if not self.horizontal or not self._contains_pointer(event):
            return None
        delta = -1 if event.delta > 0 else 1
        self.canvas.xview_scroll(delta * 3, "units")
        return "break"

    def _linux_up(self, event):
        if self._contains_pointer(event):
            self.canvas.yview_scroll(-2, "units")
            return "break"
        return None

    def _linux_down(self, event):
        if self._contains_pointer(event):
            self.canvas.yview_scroll(2, "units")
            return "break"
        return None


def attach_tree_scrollbars(parent, tree: ttk.Treeview):
    holder = ttk.Frame(parent)
    holder.pack(fill="both", expand=True)
    v = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
    h = ttk.Scrollbar(holder, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=v.set, xscrollcommand=h.set)
    tree.grid(row=0, column=0, sticky="nsew")
    v.grid(row=0, column=1, sticky="ns")
    h.grid(row=1, column=0, sticky="ew")
    holder.grid_rowconfigure(0, weight=1)
    holder.grid_columnconfigure(0, weight=1)
    return holder
