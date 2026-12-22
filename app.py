import ctypes
import os
import sys
import threading
import time
import socket
import uvicorn
import webview
from server import app as fastapi_app


APP_TITLE = "TracePilot"


def get_resource_path(relative_path: str) -> str:
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def set_windows_icon(title: str, icon_path: str) -> None:
    if sys.platform != "win32" or not os.path.exists(icon_path):
        return

    user32 = ctypes.windll.user32
    hwnd = 0
    for _ in range(40):
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            break
        time.sleep(0.1)

    if not hwnd:
        return

    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x00000010
    WM_SETICON = 0x0080
    ICON_SMALL = 0
    ICON_BIG = 1

    hicon_small = user32.LoadImageW(None, icon_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
    hicon_big = user32.LoadImageW(None, icon_path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
    if hicon_small:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
    if hicon_big:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int) -> None:
    uvicorn.run(fastapi_app, host="127.0.0.1", port=port, log_level="error")


if __name__ == "__main__":
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "alipsaefulloh.tracepilot.v2"
        )

    port = get_free_port()
    server_thread = threading.Thread(target=start_server, args=(port,), daemon=True)
    server_thread.start()

    icon_file = get_resource_path("icon.ico")
    window = webview.create_window(
        APP_TITLE,
        f"http://127.0.0.1:{port}",
        width=1180,
        height=740,
        min_size=(1024, 660),
        background_color="#000000",
    )
    webview.start(lambda: set_windows_icon(APP_TITLE, icon_file))