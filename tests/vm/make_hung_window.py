"""Open a small window that stops responding on purpose (safe anywhere).

Used to demonstrate FR-SCN-008 and FIX-PRC-01: after a few seconds Windows
marks the window "(Not Responding)". Run a scan in another terminal: the
program shows up as a not-responding process, and ``fix F-NNNN`` can end it
and ``undo`` starts it again.

    python tests\\vm\\make_hung_window.py

It freezes for 10 minutes and then closes by itself.
"""
import time
import tkinter as tk

FREEZE_AFTER_MS = 2000
FREEZE_SECONDS = 600


def freeze() -> None:
    label.config(text="Frozen now. Windows will show 'Not Responding' in a few seconds.")
    root.update()
    time.sleep(FREEZE_SECONDS)   # blocks the window's message loop on purpose
    root.destroy()


root = tk.Tk()
root.title("SPD test - hung window")
label = tk.Label(root, text="This window will freeze in 2 seconds (test for Smart PC Diagnostic).",
                 padx=30, pady=30)
label.pack()
root.after(FREEZE_AFTER_MS, freeze)
root.mainloop()
