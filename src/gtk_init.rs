//! Single entry for Linux GTK initialization.
//!
//! WebKitGTK / wry require ``gtk::init`` before ``WebContext`` or
//! ``build_as_child``. Call sites must go through [`ensure_gtk_initialized`]
//! instead of calling ``gtk::init`` directly.

/// Ensure GTK is initialized (idempotent).
///
/// Returns ``Err`` when init fails and GTK is still not initialized
/// (typically a missing ``$DISPLAY``), or when the active GDK display is
/// not X11. Already-initialized X11 processes treat a late ``gtk::init``
/// error as success.
pub(crate) fn ensure_gtk_initialized() -> Result<(), String> {
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        use gtk::glib::prelude::Cast;

        // Linux tkwry embeds with a Tk XID, so its WebKitGTK side must also use
        // X11. If tkwry is first to initialize GTK, constrain GDK before it
        // opens a display. If another library already initialized GTK/GDK, the
        // backend check below turns the mismatch into a normal creation error.
        if !gtk::is_initialized() {
            gtk::gdk::set_allowed_backends("x11");
        }

        if let Err(e) = gtk::init() {
            if !gtk::is_initialized() {
                return Err(format!("GTK init failed: {e}. Is $DISPLAY set?"));
            }
        }

        let display = gtk::gdk::Display::default()
            .ok_or_else(|| "GTK initialized without a default GDK display".to_string())?;
        if display.downcast_ref::<gdkx11::X11Display>().is_none() {
            let backend = std::env::var("GDK_BACKEND")
                .ok()
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| "<unset>".to_string());
            return Err(format!(
                "tkwry requires an X11 GDK display for a Tk X11 parent, but GTK/GDK is already using a non-X11 display (GDK_BACKEND={backend}). Create the WebView before initializing GTK on another backend, or start the process with GDK_BACKEND=x11"
            ));
        }
    }
    Ok(())
}
