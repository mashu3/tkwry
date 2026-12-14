"""Tests for Tk parent-handle resolution (no WebView required)."""

from __future__ import annotations

import sys
import threading

import pytest

from tkwry import _parent
from tkwry._parent import (
    EmbedParent,
    require_tk_thread,
    tk_embed_origin,
    tk_embed_parent,
)


@pytest.fixture(autouse=True)
def _clear_parent_thread_maps() -> None:
    _parent._interp_threads.clear()
    _parent._widget_threads.clear()
    _parent._interp_refcounts.clear()
    _parent._interp_root_hooks.clear()
    yield
    _parent._interp_threads.clear()
    _parent._widget_threads.clear()
    _parent._interp_refcounts.clear()
    _parent._interp_root_hooks.clear()


def test_embed_origin_not_root_relative(tk_root) -> None:
    import tkinter as tk

    tk_root.withdraw()
    frame = tk.Frame(tk_root)
    frame.place(x=12, y=24)
    tk_root.update_idletasks()
    assert tk_embed_origin(frame, root_relative=False) == (0, 0)


def test_embed_origin_root_relative_uses_toplevel_offset(tk_root) -> None:
    import tkinter as tk

    tk_root.withdraw()
    frame = tk.Frame(tk_root)
    frame.place(x=30, y=40, width=200, height=120)
    tk_root.update_idletasks()
    x, y = tk_embed_origin(frame, root_relative=True)
    assert x == frame.winfo_rootx() - tk_root.winfo_rootx()
    assert y == frame.winfo_rooty() - tk_root.winfo_rooty()


def test_embed_parent_returns_nonzero_handle(tk_root) -> None:
    import tkinter as tk

    frame = tk.Frame(tk_root, width=200, height=150)
    frame.pack_propagate(False)
    frame.pack()
    tk_root.update_idletasks()

    embed = tk_embed_parent(frame)
    assert isinstance(embed, EmbedParent)
    assert embed.handle != 0


def test_linux_embed_parent_rejects_non_x11_tk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeTk:
        def call(self, *args: str) -> str:
            assert args == ("tk", "windowingsystem")
            return "wayland"

    class FakeWidget:
        tk = FakeTk()

        def update_idletasks(self) -> None:
            pass

        def winfo_id(self) -> int:
            raise AssertionError("winfo_id must not be read for non-X11 Tk")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(_parent, "require_tk_thread", lambda _widget: None)

    with pytest.raises(RuntimeError, match="requires Tk's x11 windowing system"):
        tk_embed_parent(FakeWidget())  # type: ignore[arg-type]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-only drawable probe")
def test_mac_real_tk_drawable_probe_succeeds(tk_root) -> None:
    """Exercise the real TkMacOSX drawable probe against the running Tk build."""
    import tkinter as tk
    from ctypes import c_void_p

    frame = tk.Frame(tk_root, width=240, height=180)
    frame.pack_propagate(False)
    frame.pack()
    tk_root.update_idletasks()

    tcl_lib = frame.tk.call("info", "library")
    dylib = _parent._mac_tk_dylib(tcl_lib)
    drawable = _parent._mac_drawable(frame, dylib)
    assert drawable != 0

    lookup = _parent._mac_nsview_lookup(dylib)
    nsview = lookup(c_void_p(drawable))
    assert nsview != 0

    embed = tk_embed_parent(frame)
    assert embed.handle == nsview


def test_require_tk_thread_rejects_other_thread(tk_root) -> None:
    import tkinter as tk

    from tkwry._parent import check_tk_thread_id

    frame = tk.Frame(tk_root)
    require_tk_thread(frame)
    # Capture a plain int on the Tk thread. Never pass the widget into a
    # worker — even reading it from another thread can abort on Linux.
    owner = threading.get_ident()
    errors: list[str] = []

    def worker() -> None:
        try:
            check_tk_thread_id(owner)
        except RuntimeError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert len(errors) == 1
    assert "thread" in errors[0].lower()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-only lookup path")
def test_mac_nsview_lookup_uses_existing_widget_tcl(
    tk_root, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tkinter as tk

    from tkwry import _parent

    created: list[object] = []
    original_tk = tk.Tk

    def tracking_tk(*args: object, **kwargs: object):
        root = original_tk(*args, **kwargs)
        created.append(root)
        return root

    monkeypatch.setattr(tk, "Tk", tracking_tk)
    _parent._mac_tk_dylib_cache.clear()

    frame = tk.Frame(tk_root, width=200, height=150)
    frame.pack_propagate(False)
    frame.pack()
    tk_root.update_idletasks()

    embed = tk_embed_parent(frame)
    assert embed.handle != 0
    assert created == []


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-only dylib cache")
def test_mac_tk_dylib_cached_per_tcl_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tkwry import _parent

    loaded: list[str] = []

    def fake_cdll(path: str) -> object:
        loaded.append(path)
        return object()

    monkeypatch.setattr(_parent, "CDLL", fake_cdll)
    monkeypatch.setattr(
        _parent,
        "_mac_libtk_path",
        lambda tcl_lib: f"/fake/{tcl_lib}/libtk.dylib",
    )
    _parent._mac_tk_dylib_cache.clear()

    dylib_a = _parent._mac_tk_dylib("tcl-a")
    dylib_b = _parent._mac_tk_dylib("tcl-b")
    dylib_a_again = _parent._mac_tk_dylib("tcl-a")

    assert dylib_a is not dylib_b
    assert dylib_a is dylib_a_again
    assert loaded == ["/fake/tcl-a/libtk.dylib", "/fake/tcl-b/libtk.dylib"]


def test_interp_threads_cleaned_when_tk_root_destroyed(tk_root) -> None:
    import tkinter as tk

    frame = tk.Frame(tk_root)
    require_tk_thread(frame)
    interp = id(tk_root.tk)
    assert interp in _parent._interp_threads

    tk_root.destroy()

    assert interp not in _parent._interp_threads
    assert interp not in _parent._interp_refcounts


def test_mac_winfo_id_pointer_candidates_sign_extends_high_bit() -> None:
    candidates = _parent._mac_winfo_id_pointer_candidates(0xFFFF_FFAB)
    assert 0xFFFF_FFAB in candidates
    assert 0xFFFFFFFFFFFF_FFAB in candidates


def test_mac_drawable_lookup_candidates_accepts_sign_extended_pointer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ctypes import c_void_p

    wid = 0xFFFF_FFAB
    full = 0xFFFFFFFFFFFF_FFAB
    lookup_calls: list[int] = []

    def fake_lookup(drawable: c_void_p) -> int:
        lookup_calls.append(drawable.value or 0)
        return 1 if drawable.value == full else 0

    assert _parent._mac_drawable_lookup_candidates(wid, fake_lookup) == full
    assert full in lookup_calls


def test_mac_drawable_from_tk_window_falls_back_to_winfo_id_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ctypes import c_void_p

    wid = 0x0000_00AB
    full = 0xFFFF_FF00_0000_00AB

    def fake_from_address(addr: int) -> c_void_p:
        return c_void_p(0)

    def fake_lookup(drawable: c_void_p) -> int:
        return 1 if drawable.value == full else 0

    monkeypatch.setattr(_parent, "sizeof", lambda _type: 8)
    monkeypatch.setattr(_parent.c_void_p, "from_address", fake_from_address)
    monkeypatch.setattr(_parent, "_mac_nsview_lookup", lambda _dylib: fake_lookup)
    monkeypatch.setattr(
        _parent,
        "_mac_drawable_lookup_candidates",
        lambda w, _lookup: full if w == wid else None,
    )

    assert (
        _parent._mac_drawable_from_tk_window(1000, wid, object(), cache_key=None)
        == full
    )


def test_tk_window_drawable_offsets_scale_with_pointer_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_parent, "sizeof", lambda _type: 8)
    assert _parent._tk_window_drawable_offsets() == (40, 48, 32)
    assert _parent._tk_window_drawable_offset_candidates()[:3] == (40, 48, 32)

    monkeypatch.setattr(_parent, "sizeof", lambda _type: 4)
    assert _parent._tk_window_drawable_offsets() == (20, 24, 16)
    assert _parent._tk_window_drawable_offset_candidates()[:3] == (20, 24, 16)


def test_mac_root_relative_when_top_ns_missing() -> None:
    assert _parent._mac_root_relative(handle=100, top_ns=0) is True


def test_mac_root_relative_when_handles_match() -> None:
    assert _parent._mac_root_relative(handle=100, top_ns=100) is True


def test_mac_root_relative_when_handles_differ() -> None:
    assert _parent._mac_root_relative(handle=100, top_ns=200) is False


def test_mac_widget_ready_for_native_bounds_handles_destroyed_widget(
    tk_root,
) -> None:
    import tkinter as tk

    frame = tk.Frame(tk_root)
    frame.destroy()
    assert _parent._mac_widget_ready_for_native_bounds(frame) is False


def test_mac_drawable_from_tk_window_probes_offsets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ctypes import c_void_p

    wid = 0x0000_00AB
    full = 0xFFFF_FF00_0000_00AB
    calls: list[int] = []
    lookup_calls: list[int] = []

    def fake_from_address(addr: int) -> c_void_p:
        calls.append(addr)
        offset = addr - 1000
        value = full if offset == 24 else 0
        return c_void_p(value)

    def fake_lookup(drawable: c_void_p) -> int:
        lookup_calls.append(drawable.value or 0)
        return 1 if drawable.value == full else 0

    monkeypatch.setattr(_parent, "sizeof", lambda _type: 4)
    monkeypatch.setattr(_parent.c_void_p, "from_address", fake_from_address)
    monkeypatch.setattr(_parent, "_mac_nsview_lookup", lambda _dylib: fake_lookup)

    assert (
        _parent._mac_drawable_from_tk_window(1000, wid, object(), cache_key=None)
        == full
    )
    assert calls == [1020, 1024]
    assert lookup_calls[0] == wid
    assert lookup_calls[-1] == full


def test_mac_drawable_from_tk_window_rejects_low32_without_native_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ctypes import c_void_p

    wid = 0x0000_00AB
    full = 0xFFFF_FF00_0000_00AB

    def fake_from_address(addr: int) -> c_void_p:
        offset = addr - 1000
        return c_void_p(full if offset == 20 else 0)

    monkeypatch.setattr(_parent, "sizeof", lambda _type: 4)
    monkeypatch.setattr(_parent.c_void_p, "from_address", fake_from_address)
    monkeypatch.setattr(_parent, "_mac_nsview_lookup", lambda _dylib: lambda _d: 0)
    monkeypatch.setattr(_parent, "_mac_drawable_lookup_candidates", lambda _w, _l: None)

    with pytest.raises(RuntimeError, match="Drawable sanity check failed"):
        _parent._mac_drawable_from_tk_window(1000, wid, object(), cache_key=None)


def test_mac_drawable_from_tk_window_accepts_matching_nsview_without_low32(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ctypes import c_void_p

    wid = 0x0000_00AB
    stored = 0x1234_0000_00AB
    nsview = 0xDEAD_BEEF

    def fake_from_address(addr: int) -> c_void_p:
        offset = addr - 1000
        return c_void_p(stored if offset == 24 else 0)

    def fake_lookup(drawable: c_void_p) -> int:
        value = drawable.value or 0
        if value == wid:
            return nsview
        if value == stored:
            return nsview
        return 0

    monkeypatch.setattr(_parent, "sizeof", lambda _type: 8)
    monkeypatch.setattr(_parent.c_void_p, "from_address", fake_from_address)
    monkeypatch.setattr(_parent, "_mac_nsview_lookup", lambda _dylib: fake_lookup)
    monkeypatch.setattr(_parent, "_mac_drawable_lookup_candidates", lambda _w, _l: None)

    assert (
        _parent._mac_drawable_from_tk_window(1000, wid, object(), cache_key=None)
        == stored
    )
