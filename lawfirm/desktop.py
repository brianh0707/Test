"""Desktop app: opens the firm in its own window.

    python -m lawfirm.desktop

Uses a native window (pywebview) when available, otherwise opens your web browser.
Matter files are kept in Documents/AI Law Firm.
"""
from __future__ import annotations

import sys
import time
import webbrowser

from . import config, server


def main() -> None:
    config.use_home(config.DESKTOP_HOME)
    httpd, url = server.start(server.App())
    try:
        import webview  # pywebview
    except ImportError:
        webview = None

    if webview is not None and "--browser" not in sys.argv:
        webview.create_window("AI Law Firm", url, width=1280, height=840, min_size=(900, 600))
        webview.start()
    else:
        print(f"AI Law Firm is running. Opening your browser...\nIf it doesn't open, visit:\n{url}\n"
              "Close this window (or press Ctrl+C) to quit.")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    httpd.shutdown()


if __name__ == "__main__":
    main()
