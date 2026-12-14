"""Linux X11/XWayland child-embedding regression coverage."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

from support.tk import wait_until
from tkwry import WebView


pytestmark = pytest.mark.skipif(
    sys.platform != "linux",
    reason="Linux X11/XWayland regression coverage",
)


def _display_diagnostics(tk_root, frame) -> dict[str, str]:
    return {
        "tk_windowingsystem": str(tk_root.tk.call("tk", "windowingsystem")),
        "frame_xid": hex(int(frame.winfo_id())),
        "DISPLAY": os.environ.get("DISPLAY", "<unset>"),
        "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", "<unset>"),
        "XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE", "<unset>"),
        "GDK_BACKEND": os.environ.get("GDK_BACKEND", "<unset>"),
    }


def _eval_value(web: WebView, tk_root, script: str) -> object:
    results: list[str] = []
    for _ in range(10):
        web.eval_js_with_callback(script, results.append)
        if wait_until(tk_root, lambda: bool(results), steps=20):
            return json.loads(results[-1])
    raise AssertionError(f"no eval reply for {script!r}")


def test_x11_tk_child_ready_eval_resize_destroy_keeps_tk_alive(tk_root) -> None:
    import tkinter as tk

    if str(tk_root.tk.call("tk", "windowingsystem")) != "x11":
        pytest.skip("requires Tk running on X11/XWayland")

    sibling = tk.Label(tk_root, text="sibling")
    sibling.pack()
    frame = tk.Frame(tk_root, width=420, height=280)
    frame.pack_propagate(False)
    frame.pack(fill="both", expand=True)
    tk_root.update_idletasks()
    tk_root.update()
    diagnostics = _display_diagnostics(tk_root, frame)
    assert int(frame.winfo_id()) > 0, diagnostics

    web = WebView(
        frame,
        html="<html><body><p id='probe'>xwayland</p></body></html>",
        ephemeral=True,
    )
    assert web.wait_until_ready(timeout=10.0), diagnostics

    assert _eval_value(web, tk_root, "21 * 2") == 42, diagnostics

    frame.configure(width=560, height=340)
    tk_root.update_idletasks()
    tk_root.update()
    assert (
        _eval_value(web, tk_root, "document.getElementById('probe').textContent")
        == "xwayland"
    ), diagnostics

    frame.pack_forget()
    tk_root.update_idletasks()
    tk_root.update()
    assert not frame.winfo_ismapped(), diagnostics
    frame.pack(fill="both", expand=True)
    tk_root.update_idletasks()
    tk_root.update()
    assert (
        _eval_value(web, tk_root, "document.getElementById('probe').textContent")
        == "xwayland"
    ), diagnostics

    web.destroy()
    sibling.configure(text="still-alive")
    tk_root.update_idletasks()
    tk_root.update()
    assert sibling.winfo_exists()
    assert sibling.cget("text") == "still-alive"

    frame.destroy()
    sibling.destroy()


def test_two_sequential_x11_children_share_one_tk_root(tk_root) -> None:
    import tkinter as tk

    if str(tk_root.tk.call("tk", "windowingsystem")) != "x11":
        pytest.skip("requires Tk running on X11/XWayland")

    for text in ("first", "second"):
        frame = tk.Frame(tk_root, width=360, height=240)
        frame.pack_propagate(False)
        frame.pack(fill="both", expand=True)
        tk_root.update_idletasks()
        tk_root.update()

        web = WebView(
            frame,
            html=f"<html><body><p id='probe'>{text}</p></body></html>",
            ephemeral=True,
        )
        assert web.wait_until_ready(timeout=10.0)
        assert (
            _eval_value(web, tk_root, "document.getElementById('probe').textContent")
            == text
        )
        web.destroy()
        frame.destroy()
        tk_root.update_idletasks()
        tk_root.update()


def test_destroy_root_with_attached_x11_child_exits_cleanly(tk_root) -> None:
    if str(tk_root.tk.call("tk", "windowingsystem")) != "x11":
        pytest.skip("requires Tk running on X11/XWayland")

    script = textwrap.dedent(
        r"""
        import tkinter as tk
        from tkwry import WebView

        root = tk.Tk()
        if str(root.tk.call("tk", "windowingsystem")) != "x11":
            raise SystemExit("requires Tk running on X11/XWayland")
        frame = tk.Frame(root, width=360, height=240)
        frame.pack_propagate(False)
        frame.pack(fill="both", expand=True)
        root.update_idletasks()
        root.update()
        web = WebView(frame, html="<p>root-destroy</p>", ephemeral=True)
        if not web.wait_until_ready(timeout=10.0):
            raise SystemExit("WebView did not become ready")
        root.destroy()
        if not web.destroyed:
            raise SystemExit("WebView was not destroyed with its Tk root")
        """
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=os.environ.copy(),
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"child exited {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


def test_preinitialized_wayland_gdk_is_rejected_normally() -> None:
    if not os.environ.get("WAYLAND_DISPLAY"):
        pytest.skip("requires a live Wayland display to initialize GDK/Wayland first")

    script = textwrap.dedent(
        r"""
        import ctypes
        import ctypes.util

        library = ctypes.util.find_library("gtk-3")
        if not library:
            raise SystemExit("libgtk-3 not found")

        gtk = ctypes.CDLL(library)
        gtk.gtk_init_check.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gtk.gtk_init_check.restype = ctypes.c_int
        if not gtk.gtk_init_check(None, None):
            raise SystemExit(77)

        from tkwry._core import ensure_gtk_init

        try:
            ensure_gtk_init()
        except RuntimeError as exc:
            message = str(exc)
            print(message)
            if "non-X11 display" not in message:
                raise SystemExit(f"unexpected error: {message}")
        else:
            raise SystemExit("tkwry accepted an already-initialized non-X11 GDK display")
        """
    )
    env = os.environ.copy()
    env["GDK_BACKEND"] = "wayland"
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode == 77:
        pytest.skip("WAYLAND_DISPLAY is set but GTK cannot open the Wayland display")
    assert proc.returncode == 0, (
        f"child exited {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
