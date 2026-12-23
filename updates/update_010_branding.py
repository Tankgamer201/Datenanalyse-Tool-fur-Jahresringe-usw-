"""アプリ名とアイコンを変える更新ファイル。

  アプリ名 : Datenanalyse-Tool für Jahresringe usw
  アイコン : 年輪 (木の断面) のアイコン (初回の起動時に updates フォルダへ app_icon.ico を自動生成)

使い方: このファイルを updates フォルダに入れて、アプリを起動し直すだけです。
名前を変えたいときは、下の APP_NAME を書き換えてください。
自分のアイコンを使いたいときは、updates フォルダに同じ名前 (app_icon.ico) で置くと、そちらが使われます
(自動生成は、ファイルが無いときだけ行います)。

変わる場所:
  - ウィンドウのタイトルと、タスクバー・ウィンドウ左上のアイコン
  - 画面左上の大きな名前の文字
※デスクトップのアイコンの名前と絵は、setup_shortcut.py をもう一度実行すると新しくなります。
"""
import math
import os
from pathlib import Path

DESCRIPTION = "アプリ名を Datenanalyse-Tool für Jahresringe usw に変更し、年輪のアイコンを設定"
MIN_API = 1

# ===== ここを書き換えてください =====
APP_NAME = "Datenanalyse-Tool für Jahresringe usw"
ICON_FILE = "app_icon.ico"
# ====================================

HERE = Path(__file__).resolve().parent
ICON_PATH = HERE / ICON_FILE


def draw_rings_icon(path):
    """年輪 (木の断面) のアイコンを .ico で保存する。大きく描いてから縮小して、輪郭をなめらかにする。"""
    from PIL import Image, ImageDraw  # matplotlib の依存で一緒に入る

    S = 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = cy = S / 2
    bark, wood, ring_dark, ring_mid, pith = (92, 58, 30), (236, 205, 148), (176, 120, 58), (205, 156, 92), (122, 72, 34)
    d.ellipse((cx - 478, cy - 478, cx + 478, cy + 478), fill=bark + (255,))        # 樹皮
    d.ellipse((cx - 446, cy - 446, cx + 446, cy + 446), fill=(70, 44, 22, 255))      # 樹皮の内側 (形成層)
    d.ellipse((cx - 424, cy - 424, cx + 424, cy + 424), fill=wood + (255,))         # 木部
    radii, r, k = [], 408, 0
    while r > 34:  # 年輪: 間隔を不規則にして自然な感じにする
        radii.append(r)
        r -= 38 + 20 * math.sin(k * 1.7) ** 2 + (12 if k % 4 == 0 else 0)
        k += 1
    for i, r in enumerate(radii):  # 少しずつ中心をずらす
        dx = 22 * (1 - r / 424) * math.cos(0.8) - 10 * (r / 424)
        dy = 16 * (1 - r / 424) * math.sin(0.8) + 8 * (r / 424)
        w = 11 if i % 3 == 0 else 7
        col = ring_dark if i % 3 == 0 else ring_mid
        d.ellipse((cx + dx - r, cy + dy - r, cx + dx + r, cy + dy + r), outline=col + (255,), width=w)
    d.ellipse((cx + 8 - 30, cy + 6 - 30, cx + 8 + 30, cy + 6 + 30), fill=pith + (255,))  # 髄
    d.line((cx + 20, cy + 10, cx + 300, cy - 250), fill=(92, 58, 30, 200), width=9)      # 放射状のひび
    d.line((cx + 300, cy - 250, cx + 395, cy - 330), fill=(92, 58, 30, 120), width=6)
    img.resize((256, 256), Image.LANCZOS).save(
        path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])


def _find_label(widget, ctk, text):
    for ch in widget.winfo_children():
        if isinstance(ch, ctk.CTkLabel):
            try:
                if ch.cget("text") == text:
                    return ch
            except Exception:  # noqa: BLE001
                pass
        found = _find_label(ch, ctk, text)
        if found is not None:
            return found
    return None


def apply(m):
    # アイコンが無ければ作る (失敗しても、名前の変更は続ける)
    if not ICON_PATH.exists():
        try:
            draw_rings_icon(ICON_PATH)
        except Exception:  # noqa: BLE001
            import traceback
            m.log_update_error("branding.icon", traceback.format_exc())

    # Windows: タスクバーで python.exe にまとめられず、このアプリ専用のアイコンで表示されるようにする
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("jahresringe.datenanalyse.tool")
        except Exception:  # noqa: BLE001
            pass

    def branding(app):
        app.title(APP_NAME)

        # 画面左上の大きな名前。長いので、文字を小さくして折り返す
        lbl = _find_label(app, m.ctk, "DFT Calculator")
        if lbl is not None:
            lbl.configure(text=APP_NAME, font=m.ctk.CTkFont(size=17, weight="bold"),
                          wraplength=250, justify="left")

        if ICON_PATH.exists():
            def set_icon():  # CustomTkinterは起動直後にアイコンを設定し直すため、少し遅らせて上書きする
                try:
                    app.iconbitmap(str(ICON_PATH))
                except Exception:  # noqa: BLE001
                    pass

            app.after(300, set_icon)

    m.HOOKS["init"].append(branding)
