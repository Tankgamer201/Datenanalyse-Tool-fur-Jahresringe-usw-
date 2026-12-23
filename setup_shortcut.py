"""
Datenanalyse-Tool für Jahresringe usw のデスクトップアイコンを作るセットアップ (Windows用・初回1回だけ実行)

使い方:
  1. dft_app.py とこのファイルを、消さないフォルダに一緒に置く
  2. このファイルを実行する (ダブルクリック または  python setup_shortcut.py)
  3. デスクトップに「Datenanalyse-Tool für Jahresringe usw」のアイコン (年輪の絵) ができる。以降はそれをダブルクリックするだけ

やること:
  - 必要ライブラリ (customtkinter / numpy / matplotlib) のインストール
  - アイコン画像 (年輪) app_icon.ico の生成
  - デスクトップへのショートカット作成 (黒い画面を出さず pythonw で起動)
"""
import math
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE / "dft_app.py"
ICON = HERE / "app_icon.ico"
APP_NAME = "Datenanalyse-Tool für Jahresringe usw"  # アプリの正式名称 (ショートカットの説明に使う)
NAME = "Datenanalyse-Tool für Jahresringe usw"  # デスクトップに表示される名前 (末尾の . はファイル名に使えないため省く)


def install_deps():
    print("ライブラリを確認・インストールしています…")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet",
                           "customtkinter", "numpy", "matplotlib", "pillow-heif"])


def make_icon():
    """年輪 (木の断面) のアイコンを作る。大きく描いてから縮小して、輪郭をなめらかにする。"""
    from PIL import Image, ImageDraw  # matplotlib の依存で一緒に入る

    S = 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = cy = S / 2
    bark, wood, ring_dark, ring_mid, pith = (92, 58, 30), (236, 205, 148), (176, 120, 58), (205, 156, 92), (122, 72, 34)
    d.ellipse((cx - 478, cy - 478, cx + 478, cy + 478), fill=bark + (255,))        # 樹皮
    d.ellipse((cx - 446, cy - 446, cx + 446, cy + 446), fill=(70, 44, 22, 255))      # 樹皮の内側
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
        ICON, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    print(f"アイコンを作成しました: {ICON}")


def find_pythonw() -> str:
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(pyw if pyw.exists() else sys.executable)


def make_shortcut():
    ps = (
        '$desk=[Environment]::GetFolderPath("Desktop");'
        '$lnk=Join-Path $desk ($env:DFT_NAME + ".lnk");'
        '$s=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk);'
        '$s.TargetPath=$env:DFT_PYW;'
        '$s.Arguments=\'"\' + $env:DFT_APP + \'"\';'
        '$s.WorkingDirectory=$env:DFT_DIR;'
        '$s.IconLocation=$env:DFT_ICON;'
        '$s.Description=$env:DFT_DESC;'
        '$s.Save();'
        'Write-Output $lnk'
    )
    env = dict(os.environ, DFT_NAME=NAME, DFT_PYW=find_pythonw(), DFT_APP=str(APP),
               DFT_DIR=str(HERE), DFT_ICON=str(ICON), DFT_DESC=APP_NAME)
    out = subprocess.check_output(["powershell", "-NoProfile", "-Command", ps], env=env,
                                  text=True, encoding="utf-8", errors="replace")
    print(f"ショートカットを作成しました: {out.strip()}")


def main():
    if os.name != "nt":
        print("このセットアップは Windows 用です。")
        print(f"他のOSでは  python {APP.name}  で起動してください。")
        return
    if not APP.exists():
        print(f"{APP.name} が同じフォルダに見つかりません: {HERE}")
        return
    try:
        install_deps()
        make_icon()
        make_shortcut()
        print(f"\n完了。デスクトップの「{NAME}」をダブルクリックして起動できます。")
        print(f"※ {HERE} フォルダは移動・削除しないでください。")
    except Exception as e:  # noqa: BLE001
        print(f"\nエラー: {e}")
    if sys.stdin and sys.stdin.isatty():
        input("\nEnter キーで閉じます…")
    elif os.name == "nt":
        os.system("pause")


if __name__ == "__main__":
    main()
