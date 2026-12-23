"""
DFT (離散フーリエ変換) アプリ  ※FFTは使わず定義どおりの直接計算
  - データ数: 4 〜 10000
  - Excelからクリップボードで貼り付け / 結果もクリップボードへ
  - 出力: 複素数 / IMABS相当の絶対値 (逆変換ON時は復元値の列を追加)
  - 散布図(棒線つき)を自動描画。上位10成分は色分け・k表示。対数軸の切替あり
  - 絶対値 上位10 のランキング表
  - 逆変換: 「全成分」(Excelの逆変換と同じ) / 「選択のみ」(ランキングで選んだ成分以外を0)
  - 更新機能: このファイルと同じ場所の updates フォルダに更新ファイル(.py)を入れると、
    起動時に自動で読み込まれて本体に反映される (詳しくは updates/README.txt)

必要ライブラリ:
    pip install customtkinter numpy matplotlib
"""
import datetime
import importlib.util
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import unicodedata
from pathlib import Path
from tkinter import ttk

import customtkinter as ctk
import matplotlib

matplotlib.use("TkAgg")
import numpy as np
from matplotlib import font_manager
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

MIN_N = 4
MAX_N = 10000
TOP_N = 10
PREVIEW_ROWS = 1000

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

ACCENT = "#4da3ff"
HILITE = "#ff9f43"
OK = "#5fd08a"
NG = "#ff6b6b"
CHECKED = "☑"
UNCHECKED = "☐"
MODE_ALL = "全成分"
MODE_SEL = "選択のみ"


# ---------------------------------------------------------------- グラフの日本語フォント
def setup_jp_font():
    """日本語が描けるフォントを探して matplotlib に設定する (凡例などの文字化け対策)。"""
    candidates = [
        "Yu Gothic", "Yu Gothic UI", "Meiryo", "Meiryo UI", "MS Gothic", "MS PGothic",
        "BIZ UDGothic", "BIZ UDPGothic",  # Windows
        "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Hiragino Maru Gothic ProN",  # macOS
        "Noto Sans CJK JP", "Noto Sans JP", "IPAexGothic", "IPAGothic", "TakaoGothic", "VL Gothic",  # Linux等
    ]
    installed = {f.name for f in font_manager.fontManager.ttflist}
    found = next((c for c in candidates if c in installed), None)
    if found:
        matplotlib.rcParams["font.family"] = "sans-serif"
        matplotlib.rcParams["font.sans-serif"] = [found] + list(matplotlib.rcParams["font.sans-serif"])
    matplotlib.rcParams["axes.unicode_minus"] = False
    matplotlib.rcParams.update({
        "font.size": 11, "axes.titlesize": 13, "axes.labelsize": 11,
        "xtick.labelsize": 10, "ytick.labelsize": 10, "legend.fontsize": 10,
    })
    return found


JP_FONT = setup_jp_font()


def T(jp: str, en: str) -> str:
    """日本語フォントが無い環境では英語表記にして、文字化けを避ける。"""
    return jp if JP_FONT else en


# ---------------------------------------------------------------- 更新ファイルの自動読み込み
APP_VERSION = "1.0"
APP_API = 1  # 更新ファイル側の MIN_API がこれより大きいと「本体が古い」として読み込まない
# .exe 化したとき (frozen) は、.exe のある場所を基準にする (updates フォルダも .exe の隣に置く)
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
    else Path(__file__).resolve().parent
UPDATE_DIR = APP_DIR / "updates"
UPDATE_LOG = UPDATE_DIR / "update_errors.log"
HOOKS = {"init": [], "computed": [], "inverse": []}  # 更新ファイルが処理を差し込む場所
LOADED_UPDATES = []  # [(ファイル名, 成功したか, 説明またはエラー)]

README_TEXT = """【updates フォルダについて】

このフォルダに更新ファイル (.py) を入れて、アプリを起動し直すと、自動で読み込まれて本体に反映されます。
本体 (dft_app.py) を書き換える必要はありません。

■ ルール
- 読み込む順番はファイル名の昇順です (例: update_001.py → update_002.py)。
  同じ機能を変更した場合は、後から読み込まれたものが優先されます。
- ファイル名が _ (アンダースコア) で始まるものは無効です。外したい更新は、名前の先頭に _ を付けてください。
- 更新ファイルがエラーになっても、アプリ自体は起動します。
  失敗した内容は update_errors.log に記録され、アプリ左下に件数が表示されます。
- 更新ファイルはプログラムそのものです。信頼できるものだけを入れてください。

■ 更新ファイルの書き方 (作成者向け)
  DESCRIPTION = "何を変える更新か"     # 任意。ログに残ります
  MIN_API = 1                          # 任意。必要な本体のAPI番号

  def apply(m):
      # m は dft_app.py 本体のモジュールです。
      # 関数・定数の差し替え:     m.make_ranking = 新しい関数
      # 画面のメソッドの差し替え: m.App.redraw = 新しい関数   (第1引数は self)
      # 処理の差し込み:           m.HOOKS["computed"].append(関数)   (引数は app)

  使えるフック:
    "init"      画面の構築が終わった直後
    "computed"  DFTの計算が終わった直後
    "inverse"   逆変換の結果を反映した直後
  フックの関数は app を受け取ります。app.x(入力) app.X(DFT結果) app.xr(逆変換)
  app.rank_rows(ランキング) app.selected(選択中のk) などを使えます。

_example_update.py に動くサンプルがあります (先頭の _ を外すと有効になります)。
"""

EXAMPLE_TEXT = '''"""サンプルの更新ファイルです。先頭が _ なので、今は無効です。
有効にするには、ファイル名の先頭の _ を外して、アプリを起動し直してください。
"""
DESCRIPTION = "計算完了時に、データ数と平均値をステータスに表示するサンプル"
MIN_API = 1


def apply(m):
    # m は dft_app.py 本体のモジュールです
    def show_stats(app):
        app.set_status(f"[sample] N={len(app.x)}  平均={app.x.real.mean():.6g}", "#5fd08a")

    m.HOOKS["computed"].append(show_stats)
'''


def log_update_error(where: str, detail: str) -> None:
    try:
        UPDATE_DIR.mkdir(exist_ok=True)
        with open(UPDATE_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {where}\n{detail}\n\n")
    except OSError:
        pass


def ensure_update_folder() -> None:
    """updates フォルダと、説明・サンプルが無ければ作る。"""
    try:
        UPDATE_DIR.mkdir(exist_ok=True)
        readme = UPDATE_DIR / "README.txt"
        if not readme.exists():
            readme.write_text(README_TEXT, encoding="utf-8")
        example = UPDATE_DIR / "_example_update.py"
        if not example.exists():
            example.write_text(EXAMPLE_TEXT, encoding="utf-8")
    except OSError:
        pass


def load_updates() -> None:
    """updates フォルダの .py を名前順に読み込み、apply(m) を呼ぶ。1つ失敗しても他は続行。"""
    LOADED_UPDATES.clear()
    ensure_update_folder()
    if not UPDATE_DIR.is_dir():
        return
    main = sys.modules[__name__]
    sys.dont_write_bytecode = True  # updates フォルダに __pycache__ を作らない
    for f in sorted(UPDATE_DIR.glob("*.py"), key=lambda q: q.name.lower()):
        if f.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"dft_update_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            need = getattr(mod, "MIN_API", 1)
            if need > APP_API:
                raise RuntimeError(f"この更新は本体の新しい版 (API {need}) が必要です。dft_app.py を更新してください")
            fn = getattr(mod, "apply", None)
            if callable(fn):
                fn(main)
            LOADED_UPDATES.append((f.name, True, str(getattr(mod, "DESCRIPTION", ""))))
        except Exception as e:  # noqa: BLE001
            log_update_error(f.name, traceback.format_exc())
            LOADED_UPDATES.append((f.name, False, f"{type(e).__name__}: {e}"))


def run_hooks(name: str, app) -> None:
    for fn in list(HOOKS.get(name, [])):
        try:
            fn(app)
        except Exception:  # noqa: BLE001
            log_update_error(f"hook:{name} ({getattr(fn, '__name__', fn)})", traceback.format_exc())


def open_update_folder() -> None:
    ensure_update_folder()
    try:
        if os.name == "nt":
            os.startfile(str(UPDATE_DIR))  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(UPDATE_DIR)])
        else:
            subprocess.Popen(["xdg-open", str(UPDATE_DIR)])
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- DFT本体
def dft(x: np.ndarray, progress=None) -> np.ndarray:
    """X[k] = Σ x[n] e^{-2πi kn/N} を O(N^2) で直接計算 (FFTではない)。
    メモリ節約のため k をチャンク分割して行列積で計算する。"""
    N = len(x)
    n = np.arange(N, dtype=np.int64)
    out = np.empty(N, dtype=np.complex128)
    chunk = max(1, 3_000_000 // N)
    for s in range(0, N, chunk):
        e = min(s + chunk, N)
        k = np.arange(s, e, dtype=np.int64)[:, None]
        idx = (k * n[None, :]) % N  # 整数で剰余を取り精度を確保
        W = np.exp(-2j * np.pi * idx / N)
        out[s:e] = W @ x
        if progress:
            progress(e / N)
    return out


def idft(X: np.ndarray, ks=None, progress=None) -> np.ndarray:
    """逆変換 x[n] = (1/N) Σ_{k∈ks} X[k] e^{+2πi kn/N} (直接計算)。
    ks=None なら全成分 (通常の逆DFT)。ks を指定すると、それ以外の成分は 0 として扱う。"""
    N = len(X)
    ks = np.arange(N, dtype=np.int64) if ks is None else np.array(sorted(ks), dtype=np.int64)
    out = np.zeros(N, dtype=np.complex128)
    if ks.size == 0:
        return out
    Xk = X[ks]
    chunk = max(1, 3_000_000 // ks.size)
    for s in range(0, N, chunk):
        e = min(s + chunk, N)
        n = np.arange(s, e, dtype=np.int64)[:, None]
        idx = (n * ks[None, :]) % N
        out[s:e] = np.exp(2j * np.pi * idx / N) @ Xk
        if progress:
            progress(e / N)
    return out / N


def make_ranking(X: np.ndarray, fold: bool, top_n: int = TOP_N):
    """絶対値の大きい順に上位 top_n 成分を返す。
    fold=True (実数入力) のときは共役対称な後半 (k > N/2) を除外する。
    戻り値: [(順位, k, 周期, 振幅, 位相deg, 寄与率%), ...]"""
    N = len(X)
    mag = np.abs(X)
    cand = np.arange(0, N // 2 + 1) if fold else np.arange(N)
    order = cand[np.argsort(-mag[cand], kind="stable")][:top_n]
    total = float(np.sum(mag ** 2))
    rows = []
    for r, k in enumerate(order, start=1):
        k = int(k)
        single = k == 0 or (N % 2 == 0 and k == N // 2)
        mult = 2.0 if (fold and not single) else 1.0  # 共役ペア分を合算
        share = mult * mag[k] ** 2 / total * 100 if total > 0 else 0.0
        period = "DC (平均)" if k == 0 else f"{N / k:.6g}"
        rows.append((r, k, period, float(mag[k]), float(np.degrees(np.angle(X[k]))), share))
    return rows


# ---------------------------------------------------------------- 入出力
def parse_cell(text: str) -> complex:
    # 全角の数字・記号 (１２３．５ など) は半角にそろえる。Excelの「1,234.5」の桁区切りカンマは除去する
    t = unicodedata.normalize("NFKC", text).strip().replace(" ", "").replace(",", "")
    t = t.replace("i", "j").replace("I", "j").replace("J", "j")
    return complex(t)


def parse_clipboard(raw: str, two_col: bool) -> np.ndarray:
    rows = [r for r in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n") if r.strip()]
    values = []
    for i, row in enumerate(rows):
        cells = row.split("\t")
        try:
            if two_col:
                v = complex(parse_cell(cells[0]).real, parse_cell(cells[1]).real)
            else:
                v = parse_cell(cells[0])
        except (ValueError, IndexError):
            if not values:  # 先頭の見出し・単位などの行 (数値が始まるまで) はスキップ
                continue
            raise ValueError(f"{i + 1} 行目を数値として読み取れません: 「{row[:30]}」")
        values.append(v)
    return np.array(values, dtype=np.complex128)


def fmt_complex(z: complex) -> str:
    # ExcelのIMABSなどがそのまま読める "a+bi" 形式
    return f"{z.real:.15g}{z.imag:+.15g}i"


# ---------------------------------------------------------------- アプリ
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(f"DFT Calculator  v{APP_VERSION}")
        self.geometry("1320x900")
        self.minsize(1040, 760)

        self.x = None
        self.X = None
        self.xr = None
        self.xr_full = None  # 全成分の逆変換 (キャッシュ)
        self.inv_token = 0
        self.rank_rows = []
        self.selected = set()  # 「選択のみ」モードで逆変換に使う k
        self.fold_used = False
        self.is_real = False
        self.busy = False

        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self._build_main()
        self.redraw()
        run_hooks("init", self)

    # ---------- UI構築
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, width=300, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)

        # 下側の部品 (先に配置して、窓が低くても隠れないようにする)
        self.theme_switch = ctk.CTkSwitch(side, text="ダークモード", command=self.on_theme)
        self.theme_switch.select()
        self.theme_switch.pack(padx=20, pady=(0, 14), side="bottom", anchor="w")
        self.btn_updates = ctk.CTkButton(side, text="📂 updates フォルダを開く", height=28,
                                         font=ctk.CTkFont(size=12), fg_color="gray35",
                                         hover_color="gray25", command=open_update_folder)
        self.btn_updates.pack(padx=20, pady=(0, 6), side="bottom", fill="x")
        n_ok = sum(1 for u in LOADED_UPDATES if u[1])
        n_ng = len(LOADED_UPDATES) - n_ok
        upd_text = f"適用中の更新: {n_ok} 件"
        if n_ng:
            upd_text += f" / 失敗 {n_ng} 件 (updates/update_errors.log)"
        self.lbl_updates = ctk.CTkLabel(side, text=upd_text, font=ctk.CTkFont(size=11),
                                        text_color=NG if n_ng else "gray60", wraplength=250, justify="left")
        self.lbl_updates.pack(padx=20, pady=(0, 4), side="bottom", anchor="w")

        ctk.CTkLabel(side, text="DFT Calculator", font=ctk.CTkFont(size=24, weight="bold")).pack(
            padx=20, pady=(22, 0), anchor="w"
        )
        ctk.CTkLabel(
            side, text="離散フーリエ変換 (FFT不使用)", font=ctk.CTkFont(size=12), text_color="gray70"
        ).pack(padx=20, pady=(0, 12), anchor="w")

        ctk.CTkLabel(side, text="入力形式", font=ctk.CTkFont(weight="bold")).pack(padx=20, anchor="w")
        self.mode = ctk.CTkSegmentedButton(side, values=["1列 (実数/複素数)", "2列 (実部・虚部)"])
        self.mode.set("1列 (実数/複素数)")
        self.mode.pack(padx=20, pady=(6, 10), fill="x")

        ctk.CTkLabel(side, text="オプション", font=ctk.CTkFont(weight="bold")).pack(padx=20, anchor="w")
        self.chk_inv = ctk.CTkCheckBox(side, text="逆変換 (IDFT) を行う", command=self.update_inverse)
        self.chk_inv.pack(padx=20, pady=(8, 4), anchor="w")
        ctk.CTkLabel(side, text="逆変換に使う成分", font=ctk.CTkFont(size=12),
                     text_color="gray70").pack(padx=20, anchor="w")
        self.inv_mode = ctk.CTkSegmentedButton(side, values=[MODE_ALL, MODE_SEL],
                                               command=lambda v: self.update_inverse())
        self.inv_mode.set(MODE_ALL)
        self.inv_mode.pack(padx=20, pady=(2, 8), fill="x")
        self.chk_fold = ctk.CTkCheckBox(side, text="実数入力は共役側を除いて順位付け")
        self.chk_fold.select()
        self.chk_fold.pack(padx=20, pady=4, anchor="w")
        self.chk_log = ctk.CTkCheckBox(side, text="振幅を対数軸で表示", command=self.redraw)
        self.chk_log.pack(padx=20, pady=(4, 12), anchor="w")

        self.btn_paste = ctk.CTkButton(
            side, text="📋  貼り付けて計算", height=44, font=ctk.CTkFont(size=15, weight="bold"),
            command=self.on_paste,
        )
        self.btn_paste.pack(padx=20, pady=4, fill="x")

        self.btn_copy = ctk.CTkButton(
            side, text="📤  結果をコピー", height=44, font=ctk.CTkFont(size=15, weight="bold"),
            fg_color="#2e8b57", hover_color="#256f46", state="disabled", command=self.on_copy,
        )
        self.btn_copy.pack(padx=20, pady=4, fill="x")

        self.progress = ctk.CTkProgressBar(side)
        self.progress.set(0)
        self.progress.pack(padx=20, pady=(12, 4), fill="x")

        self.status = ctk.CTkLabel(side, text="Excelでセル範囲をコピーしてください", wraplength=250,
                                   justify="left", text_color="gray70")
        self.status.pack(padx=20, pady=4, anchor="w")

        card = ctk.CTkFrame(side, corner_radius=12)
        card.pack(padx=20, pady=10, fill="x")
        self.lbl_n = self._info_row(card, "データ数 N", "-")
        self.lbl_time = self._info_row(card, "計算時間", "-")
        self.lbl_peak = self._info_row(card, "最大振幅 (k)", "-")
        self.lbl_err = self._info_row(card, "元との差(最大)", "-")

        ctk.CTkLabel(
            side,
            text=f"データ数: {MIN_N} 〜 {MAX_N} / 見出し行は無視\n"
                 "※Excelは「表示されている桁」のまま\n   コピーされます (桁数を増やして下さい)",
            font=ctk.CTkFont(size=11), text_color="gray60", justify="left",
        ).pack(padx=20, pady=(0, 8), anchor="w")

    def _info_row(self, parent, title, value):
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=12, pady=4)
        ctk.CTkLabel(f, text=title, text_color="gray70").pack(side="left")
        lbl = ctk.CTkLabel(f, text=value, font=ctk.CTkFont(weight="bold"))
        lbl.pack(side="right")
        return lbl

    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew", padx=16, pady=16)
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(0, weight=4)
        main.grid_rowconfigure(1, weight=3)

        # グラフ
        plot_frame = ctk.CTkFrame(main, corner_radius=12)
        plot_frame.grid(row=0, column=0, sticky="nsew", pady=(0, 12))
        self.fig = Figure(figsize=(8, 4.5), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_frame)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=6, pady=6)

        # タブ (ランキング / 全結果)
        tabs = ctk.CTkTabview(main, corner_radius=12)
        tabs.grid(row=1, column=0, sticky="nsew")
        t_rank = tabs.add(f"🏆 ランキング TOP{TOP_N}")
        t_all = tabs.add("全結果")

        # --- ランキング表 (行クリックで逆変換に使う成分を選択)
        t_rank.grid_columnconfigure(0, weight=1)
        t_rank.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            t_rank, text="行をクリックで ☑/☐ を切替 (「選択のみ」モードになります)。☑ の成分だけで逆変換し、☐ は 0 にします",
            font=ctk.CTkFont(size=12), text_color="gray70",
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))

        self.tree_style = ttk.Style(self)
        self._style_tree()
        cols = ("sel", "rank", "k", "period", "amp", "phase", "share")
        heads = ("使用", "順位", "k", "周期 N/k (サンプル)", "振幅 |X[k]|", "位相 (deg)", "エネルギー寄与 (%)")
        widths = (60, 60, 70, 150, 160, 110, 150)
        self.tree = ttk.Treeview(t_rank, columns=cols, show="headings", height=TOP_N,
                                 style="Rank.Treeview", selectmode="none")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="center")
        self.tree.grid(row=1, column=0, sticky="nsew")
        self.tree.bind("<Button-1>", self.on_tree_click)

        bar = ctk.CTkFrame(t_rank, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="e", pady=(6, 0))
        self.btn_all = ctk.CTkButton(bar, text="全選択", width=90, height=30, state="disabled",
                                     command=lambda: self.set_selection(True))
        self.btn_none = ctk.CTkButton(bar, text="全解除", width=90, height=30, state="disabled",
                                      fg_color="gray40", hover_color="gray30",
                                      command=lambda: self.set_selection(False))
        self.btn_copy_rank = ctk.CTkButton(bar, text="ランキングをコピー", width=160, height=30,
                                           state="disabled", command=self.on_copy_rank)
        self.btn_all.pack(side="left", padx=4)
        self.btn_none.pack(side="left", padx=4)
        self.btn_copy_rank.pack(side="left", padx=4)

        # --- 全結果プレビュー
        t_all.grid_columnconfigure(0, weight=1)
        t_all.grid_rowconfigure(0, weight=1)
        self.preview = ctk.CTkTextbox(t_all, font=ctk.CTkFont(family="Consolas", size=13), wrap="none")
        self.preview.grid(row=0, column=0, sticky="nsew")
        self.preview.configure(state="disabled")

    def _style_tree(self):
        dark = ctk.get_appearance_mode() == "Dark"
        bg = "#2b2b2b" if dark else "#f2f2f2"
        fg = "#e6e6e6" if dark else "#222222"
        head_bg = "#1f1f1f" if dark else "#dcdcdc"
        s = self.tree_style
        s.theme_use("clam")
        s.configure("Rank.Treeview", background=bg, fieldbackground=bg, foreground=fg,
                    rowheight=23, borderwidth=0, font=("Segoe UI", 11))
        s.configure("Rank.Treeview.Heading", background=head_bg, foreground=ACCENT,
                    font=("Segoe UI", 11, "bold"), relief="flat", borderwidth=0)
        s.map("Rank.Treeview", background=[("selected", bg)], foreground=[("selected", fg)])
        s.map("Rank.Treeview.Heading", background=[("active", head_bg)])

    def _style_axes(self, ax):
        dark = ctk.get_appearance_mode() == "Dark"
        fg = "#e6e6e6" if dark else "#222222"
        ax.set_facecolor("#1f1f1f" if dark else "#ffffff")
        for sp in ax.spines.values():
            sp.set_color("#777777")
        ax.tick_params(colors=fg)
        ax.xaxis.label.set_color(fg)
        ax.yaxis.label.set_color(fg)
        ax.title.set_color(fg)
        ax.grid(True, color="#888888", alpha=0.3, linewidth=0.7)
        return fg

    # ---------- 共通
    def set_status(self, text, color="gray70"):
        self.status.configure(text=text, text_color=color)

    def on_theme(self):
        ctk.set_appearance_mode("dark" if self.theme_switch.get() else "light")
        self._style_tree()
        self.after(100, self.redraw)

    # ---------- 計算
    def on_paste(self):
        if self.busy:
            return
        try:
            raw = self.clipboard_get()
        except tk.TclError:
            self.set_status("クリップボードが空です", NG)
            return
        try:
            x = parse_clipboard(raw, self.mode.get().startswith("2"))
        except ValueError as e:
            self.set_status(str(e), NG)
            return
        N = len(x)
        if not (MIN_N <= N <= MAX_N):
            self.set_status(f"データ数 {N} は範囲外です ({MIN_N}〜{MAX_N})", NG)
            return

        want_fold = bool(self.chk_fold.get())
        self.busy = True
        for b in (self.btn_paste, self.btn_copy, self.btn_copy_rank, self.btn_all, self.btn_none):
            b.configure(state="disabled")
        self.progress.set(0)
        self.set_status(f"N = {N} を計算中…")
        threading.Thread(target=self._worker, args=(x, want_fold), daemon=True).start()

    def _worker(self, x, want_fold):
        t0 = time.perf_counter()
        try:
            X = dft(x, progress=lambda p: self.after(0, self.progress.set, p))
            self.after(0, self._done, x, X, want_fold, time.perf_counter() - t0)
        except Exception as e:  # noqa: BLE001
            self.after(0, self._fail, str(e))

    def _fail(self, msg):
        self.busy = False
        self.btn_paste.configure(state="normal")
        self.set_status(f"エラー: {msg}", NG)

    def _done(self, x, X, want_fold, elapsed):
        self.busy = False
        self.x, self.X = x, X
        self.is_real = bool(np.allclose(x.imag, 0.0))
        self.fold_used = want_fold and self.is_real
        self.rank_rows = make_ranking(X, self.fold_used)
        self.selected = {r[1] for r in self.rank_rows}  # 「選択のみ」の初期状態は上位すべて
        self.xr = None
        self.xr_full = None
        self.inv_token += 1

        for b in (self.btn_paste, self.btn_copy, self.btn_copy_rank, self.btn_all, self.btn_none):
            b.configure(state="normal")
        self.progress.set(1)

        mag = np.abs(X)
        kmax = int(np.argmax(mag))
        self.lbl_n.configure(text=str(len(X)))
        self.lbl_time.configure(text=f"{elapsed:.2f} s")
        self.lbl_peak.configure(text=f"{mag[kmax]:.4g} ({kmax})")

        note = "(実数入力のため共役側を除外)" if self.fold_used else ""
        self.set_status(f"計算完了 {note}\n「結果をコピー」でExcelに貼り付けできます", OK)
        self.fill_ranking()
        self.update_inverse(status=False)
        run_hooks("computed", self)

    # ---------- 逆変換
    def effective_ks(self):
        """「選択のみ」で逆変換に使う k。実数入力で共役側を除外している場合は、対になる N-k も含める。"""
        N = len(self.X)
        ks = set(self.selected)
        if self.fold_used:
            ks |= {(N - k) % N for k in self.selected}
        return ks

    def update_inverse(self, status=True):
        if self.X is None:
            return
        if not self.chk_inv.get():
            self.xr = None
            self.lbl_err.configure(text="-")
            self.redraw()
            self.fill_preview()
            return
        full = self.inv_mode.get() == MODE_ALL
        if full and self.xr_full is not None:
            self._apply_inverse(self.xr_full, status, full)
            return
        self.inv_token += 1
        token = self.inv_token
        ks = None if full else self.effective_ks()
        cast_real = self.is_real if full else self.fold_used
        self.progress.set(0)
        self.set_status("逆変換を計算中…")
        threading.Thread(target=self._inv_worker, args=(token, self.X, ks, cast_real, full, status),
                         daemon=True).start()

    def _inv_worker(self, token, X, ks, cast_real, full, status):
        try:
            xr = idft(X, ks, progress=lambda p: self.after(0, self._inv_progress, token, p))
            if cast_real:
                xr = xr.real.astype(np.complex128)  # 共役対称なので虚部は丸め誤差のみ
            self.after(0, self._inv_done, token, xr, full, status)
        except Exception as e:  # noqa: BLE001
            self.after(0, self.set_status, f"逆変換エラー: {e}", NG)

    def _inv_progress(self, token, p):
        if token == self.inv_token:
            self.progress.set(p)

    def _inv_done(self, token, xr, full, status):
        if token != self.inv_token:  # 古い計算結果は捨てる
            return
        self.progress.set(1)
        if full:
            self.xr_full = xr
        self._apply_inverse(xr, status, full)

    def _apply_inverse(self, xr, status, full):
        self.xr = xr
        self.lbl_err.configure(text=f"{np.max(np.abs(xr - self.x)):.2e}")
        if status:
            if full:
                self.set_status("全成分で逆変換しました (元データに戻ります)", OK)
            else:
                self.set_status(f"{len(self.selected)} 成分を使って逆変換 (未選択は 0)", OK)
        self.redraw()
        self.fill_preview()
        run_hooks("inverse", self)

    def _to_selection_mode(self):
        if self.inv_mode.get() != MODE_SEL:
            self.inv_mode.set(MODE_SEL)

    def on_tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        k = int(iid[1:])
        if k in self.selected:
            self.selected.discard(k)
        else:
            self.selected.add(k)
        self.tree.set(iid, "sel", CHECKED if k in self.selected else UNCHECKED)
        self._to_selection_mode()
        self.update_inverse()

    def set_selection(self, on: bool):
        if not self.rank_rows:
            return
        self.selected = {r[1] for r in self.rank_rows} if on else set()
        for r in self.rank_rows:
            self.tree.set(f"k{r[1]}", "sel", CHECKED if on else UNCHECKED)
        self._to_selection_mode()
        self.update_inverse()

    # ---------- 表示
    def redraw(self):
        self.fig.clear()
        dark = ctk.get_appearance_mode() == "Dark"
        fg = "#e6e6e6" if dark else "#222222"
        self.fig.set_facecolor("#2b2b2b" if dark else "#ebebeb")
        leg = dict(facecolor="#333333" if dark else "#ffffff", edgecolor="#777777",
                   labelcolor=fg, framealpha=0.92, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=3,
                   borderaxespad=0.0)

        if self.X is None:
            ax = self.fig.add_subplot(111)
            self._style_axes(ax)
            ax.set_title(T("貼り付けて計算するとここに表示されます", "Paste data and calculate"))
            self.canvas.draw()
            return

        two = self.xr is not None
        gs = self.fig.add_gridspec(1, 2, width_ratios=[3, 2]) if two \
            else self.fig.add_gridspec(1, 1)
        ax = self.fig.add_subplot(gs[0, 0])
        self._style_axes(ax)

        N = len(self.X)
        mag = np.abs(self.X)
        logy = bool(self.chk_log.get())
        floor = max(float(mag.max()) * 1e-6, 1e-300)
        y = np.maximum(mag, floor) if logy else mag
        kmax_view = N // 2 if self.fold_used else N - 1  # 実数入力は左右対称なので片側だけ表示
        k = np.arange(N)
        v = k <= kmax_view
        small = N <= 300

        base = floor if logy else 0.0
        ax.vlines(k[v], base, y[v], color=ACCENT, alpha=0.45, linewidth=1.2 if small else 0.7)
        ax.scatter(k[v], y[v], s=26 if small else 7, color=ACCENT, linewidths=0, label="|X[k]|", zorder=3)

        top_k = np.array([r[1] for r in self.rank_rows], dtype=int)
        ax.scatter(top_k, y[top_k], s=70, color=HILITE, edgecolors="white", linewidths=0.8,
                   label=T(f"上位{len(top_k)}", f"Top {len(top_k)}"), zorder=5)
        for kk in top_k:
            ax.annotate(str(kk), (kk, y[kk]), textcoords="offset points", xytext=(0, 8),
                        ha="center", fontsize=9, color=HILITE, zorder=6)

        if two and self.inv_mode.get() == MODE_SEL:
            sel_k = np.array(sorted(self.effective_ks()), dtype=int)
            if sel_k.size:
                ax.scatter(sel_k, y[sel_k], s=190, facecolors="none", edgecolors=OK, linewidths=1.8,
                           label=T("逆変換に使用", "Used for inverse"), zorder=4)

        ax.set_xlim(-0.03 * kmax_view - 1, kmax_view * 1.03 + 1)
        if logy:
            ax.set_yscale("log")
            above = y[y > floor * 1.0001]
            lo = max(floor * 0.5, float(above.min()) * 0.3) if above.size else floor * 0.5
            ax.set_ylim(lo, float(y.max()) * 3)
        else:
            ax.set_ylim(0, float(y.max()) * 1.15 if y.max() > 0 else 1)
        half = T(" 片側 k ≤ N/2", " one-sided") if self.fold_used else ""
        ax.set_title(T(f"振幅スペクトル  (N = {N}{',' if half else ''}{half})",
                       f"Amplitude spectrum (N = {N}{',' if half else ''}{half})"))
        ax.set_xlabel("k")
        ax.set_ylabel("|X[k]|")
        ax.legend(**leg)

        if two:
            ax2 = self.fig.add_subplot(gs[0, 1])
            self._style_axes(ax2)
            n = np.arange(len(self.x))
            mk = dict(marker="o", markersize=3.5) if len(n) <= 200 else {}
            ax2.plot(n, self.x.real, color="#b0b0b0", lw=2.6, alpha=0.9,
                     label=T("元データ (実部)", "Original (Re)"), **mk)
            ax2.plot(n, self.xr.real, color=OK, lw=1.6, ls="--",
                     label=T("逆変換 (実部)", "Inverse (Re)"), **mk)
            if self.inv_mode.get() == MODE_ALL:
                sub = T("全成分", "all components")
            else:
                sub = T(f"選択 {len(self.selected)} 成分", f"{len(self.selected)} selected")
            ax2.set_title(T(f"逆変換: {sub}", f"Inverse: {sub}"))
            ax2.set_xlabel("n")
            ax2.set_ylabel("x[n]")
            ax2.margins(x=0.02)
            ax2.legend(**leg)
        try:
            self.fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass
        self.canvas.draw()

    def fill_ranking(self):
        self.tree.delete(*self.tree.get_children())
        for r, k, period, amp, ph, share in self.rank_rows:
            mark = CHECKED if k in self.selected else UNCHECKED
            self.tree.insert("", "end", iid=f"k{k}",
                             values=(mark, r, k, period, f"{amp:.6g}", f"{ph:.2f}", f"{share:.2f}"))

    def fill_preview(self):
        X, xr = self.X, self.xr
        n = min(len(X), PREVIEW_ROWS)
        head = f"{'k':<6}{'複素数 X[k]':<36}{'IMABS |X[k]|':<24}"
        if xr is not None:
            head += "逆変換 x[n]"
        lines = [head]
        for k in range(n):
            line = f"{k:<6}{fmt_complex(X[k]):<36}{abs(X[k]):<24.10g}"
            if xr is not None:
                line += fmt_complex(xr[k])
            lines.append(line)
        if len(X) > n:
            lines.append(f"… 以下省略 (全 {len(X)} 行。コピーには全行が含まれます)")
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", "\n".join(lines))
        self.preview.configure(state="disabled")

    # ---------- コピー
    def _to_clipboard(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()  # アプリ終了後もクリップボードを保持

    def on_copy(self):
        if self.X is None:
            return
        X, xr = self.X, self.xr
        lines = []
        for i, z in enumerate(X):
            cols = [fmt_complex(z), f"{abs(z):.15g}"]
            if xr is not None:
                cols.append(fmt_complex(xr[i]))
            lines.append("\t".join(cols))
        self._to_clipboard("\n".join(lines))
        ncol = 3 if xr is not None else 2
        if xr is not None:
            label = "複素数 / 絶対値 / 逆変換" + ("(全成分)" if self.inv_mode.get() == MODE_ALL else "(選択成分のみ)")
        else:
            label = "複素数 / 絶対値"
        self.set_status(f"{len(X)} 行 × {ncol} 列をコピーしました ({label})", OK)

    def on_copy_rank(self):
        if not self.rank_rows:
            return
        lines = ["使用\t順位\tk\t周期\t振幅\t位相(deg)\tエネルギー寄与(%)"]
        for r, k, period, amp, ph, share in self.rank_rows:
            use = "○" if k in self.selected else ""
            lines.append(f"{use}\t{r}\t{k}\t{period}\t{amp:.15g}\t{ph:.6g}\t{share:.6g}")
        self._to_clipboard("\n".join(lines))
        self.set_status("ランキング表をコピーしました", OK)


if __name__ == "__main__":
    load_updates()  # updates フォルダの更新ファイルを取り込んでから起動する
    App().mainloop()
