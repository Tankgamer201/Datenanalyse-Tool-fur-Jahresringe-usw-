"""年輪幅ツール (更新ファイル)

事前に update_020_graph_tool.py (右上のタブ機能) が updates フォルダに入っている必要があります。
入れて起動し直すと、右上のタブに「🌳 年輪幅ツール」が追加されます。

使い方:
  1. 「画像を開く」で年輪の画像 (スキャン・写真) を開く (画像の貼り付けも可)
  2. 「📏 スケール設定」にして、画像の中のスケールバーの両端をドラッグでなぞる
     → 下の「実際の長さ (mm)」を入れると、1 mm あたりのピクセル数が決まる
     (スキャナのDPIが分かるときは「DPIから設定」でも可)
  3. 「✏ 測線を引く」にして、年輪の中心から外側へ向かってドラッグで線を引く
  4. 線上の明るさから、年輪の境界を自動で検出し、境界どうしの距離を年輪幅 (mm) として表に出す
  5. 検出が違っているところは、下のグラフをクリックして境界を追加・削除する
  6. 表をコピー / CSV保存

しくみ:
  測線に沿って画像の明るさを調べ (線の太さぶんを平均してノイズを減らす)、
  暗い帯 (晩材) を「明るさの谷」として検出する。谷から、境界の位置を次のどれかで決める。
    - 外側の端 : 暗い帯のあと、急に明るくなる位置 (針葉樹などの一般的な境界)
    - 最小位置 : 暗い帯の中心
    - 内側の端 : 暗くなり始める位置
  年輪幅 = 隣り合う境界の距離。中心から最初の境界までも1本として数えられる。

操作: ホイール = 拡大縮小 / 右ドラッグ(または 👁表示モードの左ドラッグ) = 移動
"""
import datetime
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import traceback
import unicodedata
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

import numpy as np
from matplotlib.figure import Figure

DESCRIPTION = "年輪幅ツール (画像のスケール設定・測線・年輪境界の自動検出と年輪幅の算出)"
MIN_API = 1

PAGE_RING = "🌳 年輪幅ツール"
M = None  # apply() で dft_app 本体のモジュールが入る

MODE_VIEW, MODE_SCALE, MODE_LINE, MODE_MARK = "👁 表示", "📏 スケール", "✏ 測線", "📍 境界"
DETECT_AUTO, DETECT_MANUAL = "🤖 自動", "✋ 手動"
BOUND_MODES = ["外側の端 (急に明るくなる位置)", "暗い帯の最小位置 (中心)", "内側の端 (急に暗くなる位置)"]
HINTS = {
    MODE_VIEW: "ドラッグで画像を移動、ホイールで拡大縮小します。",
    MODE_SCALE: "画像のスケールバー(定規)の両端を、ドラッグでなぞってください。",
    MODE_LINE: "年輪の中心から外側へ向かって、ドラッグで線を引いてください。引くたびに、新しい測線として追加されます (複数の測線を引けます)。",
    MODE_MARK: "測線の上で、年輪の境界の位置をクリックして追加します。境界の近くをつかんでドラッグすると移動、"
               "Shift+クリックで削除です。拡大すると正確に打てます。",
}
F_WIDTH_ONE = "年輪幅だけを1列 (選んだ測線)"
F_WIDTH_MEAN = "年輪幅だけを1列 (全測線の平均)"
F_WIDTH_SIDE = "年輪幅だけを横に並べる (1測線 = 1列)"
F_WIDTH_STACK = "年輪幅だけを縦に1列でつなぐ (全測線)"
F_TABLE_ONE = "詳細な表 (選んだ測線)"
F_TABLE_ALL = "詳細な表 (全測線を縦に並べる)"
OUT_FORMATS = [F_WIDTH_ONE, F_WIDTH_MEAN, F_WIDTH_SIDE, F_WIDTH_STACK, F_TABLE_ONE, F_TABLE_ALL]
HEAD_DEFAULT = {F_WIDTH_ONE: False, F_WIDTH_MEAN: False, F_WIDTH_SIDE: True, F_WIDTH_STACK: False,
                F_TABLE_ONE: True, F_TABLE_ALL: True}  # 見出し行の、おすすめの初期値
LINE_COLORS = ["#ff9f43", "#69f0ae", "#b388ff", "#4dd0e1", "#f06292", "#aed581", "#ffd54f", "#90caf9"]
DETECT_HINTS = {
    DETECT_AUTO: "測線の明るさから、境界を自動で検出します。違うところは、手で追加・削除できます。",
    DETECT_MANUAL: "自動検出はしません。「📍 境界」モードで測線上をクリックするか、下のグラフをクリックして、"
                   "境界を打ってください。",
}


def _T(jp, en):
    return M.T(jp, en) if M is not None else jp


def num(text):
    t = unicodedata.normalize("NFKC", str(text)).strip().replace(",", "")
    try:
        return float(t) if t else None
    except ValueError:
        return None


# ================================================================ 解析 (GUIに依存しない部分)
def to_gray(img):
    """PIL画像 → 明るさ (0〜255) の配列。16bit画像は全体の明るさの幅に合わせて 0〜255 にする。"""
    if img.mode.startswith("I") or img.mode == "F":
        a = np.asarray(img, dtype=np.float32)
        lo, hi = float(a.min()), float(a.max())
        return (a - lo) * (255.0 / max(hi - lo, 1e-9))
    return np.asarray(img.convert("L"), dtype=np.float32)


def bilinear(gray, X, Y):
    h, w = gray.shape
    X = np.clip(X, 0, w - 1.001)
    Y = np.clip(Y, 0, h - 1.001)
    x0, y0 = X.astype(int), Y.astype(int)
    fx, fy = X - x0, Y - y0
    return (gray[y0, x0] * (1 - fx) * (1 - fy) + gray[y0, x0 + 1] * fx * (1 - fy)
            + gray[y0 + 1, x0] * (1 - fx) * fy + gray[y0 + 1, x0 + 1] * fx * fy)


def sample_profile(gray, p0, p1, half_px, step=1.0):
    """p0 (中心) から p1 へ引いた線に沿った明るさ。線に直角な方向に ±half_px の幅を平均する。"""
    x0, y0 = p0
    x1, y1 = p1
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 3:
        raise ValueError("測線が短すぎます")
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    vx, vy = -uy, ux
    t = np.linspace(0, L, int(L / step) + 1)
    k = max(1, int(round(2 * half_px)) + 1)
    offs = np.linspace(-half_px, half_px, k) if k > 1 else np.array([0.0])
    X = x0 + t[:, None] * ux + offs[None, :] * vx
    Y = y0 + t[:, None] * uy + offs[None, :] * vy
    return t, bilinear(gray, X, Y).mean(axis=1)


def moving_avg(y, w):
    w = max(1, int(w))
    if w % 2 == 0:
        w += 1
    if w <= 1:
        return y.copy()
    pad = w // 2
    return np.convolve(np.pad(y, (pad, pad), mode="edge"), np.ones(w) / w, mode="valid")


def prominence_min(y, i):
    """谷 i の深さ: 左右それぞれ、より低い点に出会うまでの最大値のうち小さいほう − 谷の値"""
    yi, n = y[i], len(y)
    lmax, j = yi, i - 1
    while j >= 0 and y[j] >= yi:
        lmax = max(lmax, y[j])
        j -= 1
    rmax, j = yi, i + 1
    while j < n and y[j] >= yi:
        rmax = max(rmax, y[j])
        j += 1
    return min(lmax, rmax) - yi


def detect_minima(ys, sens_pct, min_ring, dx):
    """暗い帯 (明るさの谷) の位置の index を返す。sens_pct: 谷の深さの下限 (明るさの幅に対する %)"""
    n = len(ys)
    if n < 7:
        return []
    lo, hi = np.percentile(ys, [2, 98])
    thr = max(sens_pct / 100.0 * (hi - lo), 1e-9)
    half = max(1, int(round(min_ring / dx / 2)))
    idx = np.flatnonzero((ys[1:-1] < ys[:-2]) & (ys[1:-1] <= ys[2:])) + 1
    cand = []
    for i in idx:  # 前後の min_ring/2 の範囲で一番低い谷だけを候補にする
        if ys[i] > ys[max(0, i - half):min(n, i + half + 1)].min():
            continue
        p = prominence_min(ys, int(i))
        if p >= thr:
            cand.append((p, int(i)))
    kept = []
    for p, i in sorted(cand, reverse=True):  # 近すぎる谷は、深いほうを残す
        if all(abs(i - j) >= 2 * half for j in kept):
            kept.append(i)
    return sorted(kept)


def bounds_from_minima(x, ys, mins, mode):
    """谷から、境界の位置を決める (mode: outer=急に明るくなる位置 / min=谷の最小位置 / inner=暗くなり始める位置)"""
    n = len(ys)
    g = np.gradient(ys, x)
    bounds = []
    for k, i in enumerate(mins):
        nxt = mins[k + 1] if k + 1 < len(mins) else n - 1
        prv = mins[k - 1] if k > 0 else 0
        b = float(x[i])
        if mode == "outer":
            j = i + int(np.argmax(g[i:nxt + 1]))
            if g[j] > 0:
                b = float(x[j])
        elif mode == "inner":
            j = prv + int(np.argmin(g[prv:i + 1]))
            if g[j] < 0:
                b = float(x[j])
        bounds.append(b)
    return sorted(set(bounds))


def detect_bounds(x, ys, mode, sens_pct, min_ring, dx):
    """暗い帯を谷として検出し、境界の位置 (x と同じ単位) を返す。戻り値: (谷の位置のindex, 境界のリスト)"""
    mins = detect_minima(ys, sens_pct, min_ring, dx)
    return mins, (bounds_from_minima(x, ys, mins, mode) if mins else [])


def analyze_line(gray, p0, p1, ppm, c):
    """測線の解析。ppm = 1 mm あたりのピクセル数 (スケール未設定なら 1.0 = ピクセル単位)"""
    half_px = max(0.0, c["band"] * ppm / 2)
    t, prof = sample_profile(gray, p0, p1, half_px)
    x = t / ppm
    dx = float(x[1] - x[0]) if len(x) > 1 else 1.0
    y = 255.0 - prof if c["invert"] else prof
    ys = moving_avg(y, round(c["smooth"] * ppm))
    mins, bounds = detect_bounds(x, ys, c["mode"], c["sens"], c["min_ring"], dx)
    return dict(x=x, raw=y, prof=prof, ys=ys, mins=mins, bounds=bounds, length=float(x[-1]), dx=dx)


def ring_table(bounds, length, first=True, last=True, year=None):
    """境界のリストから、年輪ごとの表を作る (内側から外側の順)"""
    if not bounds:
        return []
    edges = ([0.0] if first else []) + sorted(bounds)
    appended = False
    if last and (not edges or length - edges[-1] > 1e-9):
        edges.append(length)
        appended = True
    n = len(edges) - 1
    rows = []
    for k in range(max(n, 0)):
        note = []
        if first and k == 0:
            note.append("中心から")
        if appended and k == n - 1:
            note.append("端(不完全の可能性)")
        rows.append(dict(no=k + 1, year=(year - (n - 1 - k)) if year is not None else None,
                         a=edges[k], b=edges[k + 1], w=edges[k + 1] - edges[k], note=" / ".join(note)))
    return rows


# ================================================================ 精度向上用のデータ (人が確定した境界の保存と、検出設定の最適化)
SCHEMA = 1
DEFAULT_SETTINGS = {"save_data": False, "copy_image": True, "train_dir": None}


def default_train_dir():
    return Path(getattr(M, "APP_DIR", Path.cwd())) / "ring_training"


def settings_path():
    return Path(getattr(M, "UPDATE_DIR", Path.cwd())) / "ring_tool_settings.json"


def load_settings():
    d = dict(DEFAULT_SETTINGS)
    try:
        d.update(json.loads(settings_path().read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        pass
    return d


def save_settings(d):
    try:
        settings_path().write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def load_samples(folder):
    """保存データを読み込む。戻り値: (使えるデータのリスト, 除外した件数, 除外の理由の説明)"""
    out, skipped = [], {"scale": 0, "broken": 0, "empty": 0}
    for f in sorted((Path(folder) / "samples").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("schema") != SCHEMA:
                skipped["broken"] += 1
                continue
            ppm = (d.get("scale") or {}).get("px_per_mm")
            if not ppm:
                skipped["scale"] += 1  # スケール未設定 (単位が px) のデータは、mm の設定の最適化に使えない
                continue
            truth = sorted(float(b) for b in d.get("bounds_mm") or [])
            if not truth:
                skipped["empty"] += 1
                continue
            out.append(dict(id=d["id"], ppm=float(ppm), prof=np.asarray(d["profile"]["values"], dtype=float),
                            step=float(d["profile"].get("step_px", 1.0)), invert=bool(d["params"].get("invert")),
                            truth=truth, source=d.get("source", ""), params=d["params"], file=str(f)))
        except Exception:  # noqa: BLE001
            skipped["broken"] += 1
    return out, skipped


def match_bounds(pred, truth, tol):
    """予測と正解の境界を、tol 以内で1対1に対応づける。戻り値: (一致, 余分, 見逃し, 一致した位置の誤差のリスト)"""
    pred = sorted(pred)
    used, errs = set(), []
    for t in truth:
        best, bd = None, tol + 1.0
        for k, pv in enumerate(pred):
            if k not in used and abs(pv - t) <= tol and abs(pv - t) < bd:
                best, bd = k, abs(pv - t)
        if best is not None:
            used.add(best)
            errs.append(bd)
    return len(errs), len(pred) - len(errs), len(truth) - len(errs), errs


def sample_tol(truth, floor=0.03):
    """一致とみなす距離: その測線の年輪幅 (中央値) の 25 %。細かい年輪では厳しく、粗い年輪では緩くなる"""
    w = np.diff([0.0] + list(truth))
    return max(floor, 0.25 * float(np.median(w))) if len(w) else floor


def _prep(sample, smooth, cache):
    key = (sample["id"], round(smooth, 6))
    if key not in cache:
        ppm, step = sample["ppm"], sample["step"]
        prof = sample["prof"]
        y = 255.0 - prof if sample["invert"] else prof
        x = np.arange(len(prof)) * step / ppm
        cache[key] = (x, moving_avg(y, round(smooth * ppm)), step / ppm)
    return cache[key]


def evaluate(samples, p, cache=None, minima_cache=None):
    """検出の設定 p (smooth, min_ring, sens, mode) で、人が確定した境界をどれだけ再現できるか"""
    cache = {} if cache is None else cache
    minima_cache = {} if minima_cache is None else minima_cache
    TP = FP = FN = 0
    errs = []
    for sm in samples:
        x, ys, dx = _prep(sm, p["smooth"], cache)
        mk = (sm["id"], round(p["smooth"], 6), round(p["min_ring"], 6), round(p["sens"], 6))
        if mk not in minima_cache:
            minima_cache[mk] = detect_minima(ys, p["sens"], p["min_ring"], dx)
        mins = minima_cache[mk]
        pred = bounds_from_minima(x, ys, mins, p["mode"]) if mins else []
        truth = [t for t in sm["truth"] if t <= x[-1]]
        tol = sample_tol(truth)
        # 人がラベルを付けた範囲 (最後に打った境界まで) の外は、採点しない。
        # 年輪の一部だけにラベルを付けたデータでも、ラベルのない部分の検出が「余分」と数えられないようにする。
        if truth:
            pred = [pv for pv in pred if pv <= truth[-1] + tol]
        tp, fp, fn, e = match_bounds(pred, truth, tol)
        TP, FP, FN = TP + tp, FP + fp, FN + fn
        errs += e
    f1 = 2 * TP / (2 * TP + FP + FN) if (2 * TP + FP + FN) else 0.0
    return dict(tp=TP, fp=FP, fn=FN, f1=f1, err=float(np.mean(errs)) if errs else float("nan"))


TUNE_GRID = dict(sens=[3, 5, 8, 10, 15, 20, 30, 40], smooth=[0.0, 0.03, 0.05, 0.08, 0.12],
                 min_ring=[0.15, 0.2, 0.3, 0.45, 0.6], mode=["outer", "min", "inner"])


def tune(samples, current=None, progress=None, cancel=None):
    """保存データを最もよく再現する検出の設定を、総当たりで探す。
    選び方: ① F1 が (0.005 刻みで) 最大 ② 位置誤差が (30 μm 刻みで) 小さい ③ いまの設定に近い ④ 位置誤差が小さい。
    → 成績が実質同じなら、設定を変えない (攻めた設定が、別の画像でノイズを拾うのを避ける)。
    戻り値: (最適な設定, その成績, 現在の設定の成績)"""
    cache, mcache = {}, {}
    combos = [(sm, mr, se) for sm in TUNE_GRID["smooth"] for mr in TUNE_GRID["min_ring"] for se in TUNE_GRID["sens"]]

    def dist(p):  # いまの設定からの離れ具合 (感度・最小幅は倍率、平滑化は 0.05 mm 単位の差、境界の位置は違えば 1)
        if not current:
            return 0.0
        return (abs(math.log(max(p["sens"], 1e-6) / max(current["sens"], 1e-6)))
                + abs(math.log(p["min_ring"] / current["min_ring"]))
                + abs(p["smooth"] - current["smooth"]) / 0.05 + (0.0 if p["mode"] == current["mode"] else 1.0))

    best = None
    for n, (sm, mr, se) in enumerate(combos, start=1):
        if cancel and cancel():
            break
        for mode in TUNE_GRID["mode"]:
            p = dict(smooth=sm, min_ring=mr, sens=se, mode=mode)
            r = evaluate(samples, p, cache, mcache)
            err = r["err"] if np.isfinite(r["err"]) else 1e9
            score = (round(r["f1"] / 0.005), -round(err / 0.03), -round(dist(p), 6), -err)
            if best is None or score > best[0]:
                best = (score, p, r)
        if progress:
            progress(n / len(combos))
    base = evaluate(samples, current, cache, mcache) if current else None
    return (best[1], best[2], base) if best else (None, None, base)


# ================================================================ 画面
class RingTool:
    def __init__(self, app, page, m):
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

        self.app, self.m, self.ctk = app, m, m.ctk
        self.img = None
        self.gray = None
        self.name = ""
        self.dpi = None
        self.zoom, self.ox, self.oy = 1.0, 0.0, 0.0
        self.scale_pts = None
        self.px_per_mm = None
        self.line = None
        self.res = None
        self.bounds = []
        self.edited = False
        self.rows = []
        self.lines = []  # 測線の一覧。いま選んでいる測線の状態は、下の line / res / bounds ... を使う
        self.cur = -1  # いま選んでいる測線の番号
        self.mode = MODE_VIEW
        self._drag = self._cur = self._pan = None
        self.detect = DETECT_AUTO  # 検出方法: 自動 / 手動
        self.history = []  # 境界の編集の履歴 (元に戻す用)
        self._mark = None  # 「📍 境界」モードで、いまつかんでいる境界
        self.src_path = None  # 開いた画像のファイル (クリップボードの画像は None)
        self.settings = load_settings()
        self.train_dir = Path(self.settings["train_dir"]) if self.settings.get("train_dir") else default_train_dir()
        self._sample_ids, self._hash_cache = {}, None
        self._tk = None
        self._render_job = self._job = None
        self._fit_pending = False  # 画面の大きさが確定してから、画像全体が見える倍率に合わせる
        ctk = self.ctk

        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(0, weight=1)
        self._build_panel(page)

        right = ctk.CTkFrame(page, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=3)
        right.grid_rowconfigure(1, weight=2)

        # ---- 画像
        box = ctk.CTkFrame(right, corner_radius=10)
        box.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        self.cv = tk.Canvas(box, bg="#1b1b1b", highlightthickness=0, cursor="fleur")
        self.cv.pack(fill="both", expand=True, padx=4, pady=4)
        cv = self.cv
        cv.bind("<Configure>", lambda e: self.schedule_render())
        cv.bind("<ButtonPress-1>", self.on_press)
        cv.bind("<B1-Motion>", self.on_motion)
        cv.bind("<ButtonRelease-1>", self.on_release)
        for b in (2, 3):
            cv.bind(f"<ButtonPress-{b}>", self.on_pan_start)
            cv.bind(f"<B{b}-Motion>", self.on_pan_move)
        cv.bind("<MouseWheel>", self.on_wheel)
        cv.bind("<Button-4>", lambda e: self.on_wheel(e, 1))
        cv.bind("<Button-5>", lambda e: self.on_wheel(e, -1))

        # ---- グラフと表
        bottom = ctk.CTkFrame(right, fg_color="transparent")
        bottom.grid(row=1, column=0, sticky="nsew")
        bottom.grid_columnconfigure(0, weight=3)
        bottom.grid_columnconfigure(1, weight=2)
        bottom.grid_rowconfigure(0, weight=1)
        pbox = ctk.CTkFrame(bottom, corner_radius=10)
        pbox.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.fig = Figure(figsize=(6, 3.2), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=pbox)
        self.toolbar = NavigationToolbar2Tk(self.canvas, pbox, pack_toolbar=False)
        self.toolbar.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=4, pady=4)
        self.canvas.mpl_connect("button_press_event", self.on_plot_click)

        tbox = ctk.CTkFrame(bottom, corner_radius=10)
        tbox.grid(row=0, column=1, sticky="nsew")
        tbox.grid_columnconfigure(0, weight=1)
        tbox.grid_rowconfigure(0, weight=1)
        cols = ("no", "year", "a", "b", "w", "note")
        heads = ("番号", "年", "内側(mm)", "外側(mm)", "幅(mm)", "備考")
        widths = (42, 52, 74, 74, 72, 110)
        self.tree = ttk.Treeview(tbox, columns=cols, show="headings", style="Rank.Treeview", selectmode="browse")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="center" if c != "note" else "w")
        sb = ttk.Scrollbar(tbox, orient="vertical", command=self.tree.yview)
        sbx = ttk.Scrollbar(tbox, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=(6, 0))
        sb.grid(row=0, column=1, sticky="ns", pady=(6, 0), padx=(0, 4))
        sbx.grid(row=1, column=0, sticky="ew", padx=(6, 0), pady=(0, 4))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._draw_overlay())
        # 全測線のまとめの表 (年輪の番号ごとに、測線を横に並べて、平均も出す)
        self.tree_all = ttk.Treeview(tbox, columns=("no",), show="headings", style="Rank.Treeview", selectmode="browse")
        sb2 = ttk.Scrollbar(tbox, orient="vertical", command=self.tree_all.yview)
        sbx2 = ttk.Scrollbar(tbox, orient="horizontal", command=self.tree_all.xview)
        self.tree_all.configure(yscrollcommand=sb2.set, xscrollcommand=sbx2.set)
        for w_, kw in ((self.tree_all, dict(row=0, column=0, sticky="nsew", padx=(6, 0), pady=(6, 0))),
                       (sb2, dict(row=0, column=1, sticky="ns", pady=(6, 0), padx=(0, 4))),
                       (sbx2, dict(row=1, column=0, sticky="ew", padx=(6, 0), pady=(0, 4)))):
            w_.grid(**kw)
            w_.grid_remove()
        self._tbl_main, self._tbl_all = (self.tree, sb, sbx), (self.tree_all, sb2, sbx2)
        self.seg_tbl = ctk.CTkSegmentedButton(tbox, values=["選んだ測線", "全測線のまとめ"], command=self.on_tbl_view, height=26)
        self.seg_tbl.set("選んだ測線")
        self.seg_tbl.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 6))

        self.draw_plot()
        self._render()

    # ---------- 左のパネル
    def _label(self, text, bold=False):
        self.ctk.CTkLabel(self.panel, text=text, font=self.ctk.CTkFont(weight="bold" if bold else "normal"),
                          text_color=self.m.ACCENT if bold else "gray70").pack(anchor="w", padx=6, pady=(10, 2))

    def _entry(self, label, default, width=None):
        row = self.ctk.CTkFrame(self.panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=2)
        self.ctk.CTkLabel(row, text=label, anchor="w", text_color="gray70", font=self.ctk.CTkFont(size=12)).pack(side="left")
        e = self.ctk.CTkEntry(row, width=width or 70)
        e.insert(0, default)
        e.pack(side="right")
        e.bind("<Return>", self.schedule)
        e.bind("<FocusOut>", self.schedule)
        return e

    def _build_panel(self, page):
        ctk = self.ctk
        panel = ctk.CTkScrollableFrame(page, width=290, label_text="設定")
        panel.grid(row=0, column=0, sticky="nsw", padx=(0, 8))
        self.panel = panel

        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(4, 2))
        ctk.CTkButton(row, text="🖼 画像を開く", height=38, font=ctk.CTkFont(size=14, weight="bold"),
                      command=self.open_image).pack(side="left", expand=True, fill="x")
        ctk.CTkButton(row, text="📋", width=40, height=38, fg_color="gray35", hover_color="gray25",
                      command=self.paste_image).pack(side="left", padx=(4, 0))
        self.info = ctk.CTkLabel(panel, text="画像が開かれていません", justify="left", wraplength=250,
                                 font=ctk.CTkFont(size=12), text_color="gray70")
        self.info.pack(anchor="w", padx=6, pady=(4, 0))

        self._label("操作モード", bold=True)
        self.seg = ctk.CTkSegmentedButton(panel, values=[MODE_VIEW, MODE_SCALE, MODE_LINE, MODE_MARK],
                                          command=self.set_mode)
        self.seg.set(MODE_VIEW)
        self.seg.pack(fill="x", padx=6, pady=(0, 2))
        self.hint = ctk.CTkLabel(panel, text=HINTS[MODE_VIEW], justify="left", wraplength=250,
                                 font=ctk.CTkFont(size=12), text_color="gray60")
        self.hint.pack(anchor="w", padx=6, pady=(0, 4))

        self._label("① スケール", bold=True)
        self.e_mm = self._entry("なぞった長さ (mm)", "10", 80)
        self.scale_lbl = ctk.CTkLabel(panel, text="未設定 (単位は px になります)", justify="left", wraplength=250,
                                      font=ctk.CTkFont(size=12), text_color="gray70")
        self.scale_lbl.pack(anchor="w", padx=6, pady=(2, 2))
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=2)
        ctk.CTkButton(row, text="長さを反映", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.apply_scale_mm).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(row, text="DPIから設定", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.apply_dpi).pack(side="left", expand=True, fill="x", padx=(3, 0))
        self.e_ppm = self._entry("px/mm を直接入力", "", 80)

        self._label("② 測線 (複数引けます)", bold=True)
        self.lines_tree = ttk.Treeview(panel, columns=("name", "len", "n"), show="headings", height=4,
                                       style="Rank.Treeview", selectmode="browse")
        for c, h, w in (("name", "測線", 110), ("len", "長さ", 70), ("n", "境界", 56)):
            self.lines_tree.heading(c, text=h)
            self.lines_tree.column(c, width=w, anchor="w" if c == "name" else "center")
        self.lines_tree.pack(fill="x", padx=6, pady=(0, 4))
        self.lines_tree.bind("<<TreeviewSelect>>", self.on_line_select)
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=2)
        ctk.CTkButton(row, text="➕ 測線を追加", height=28, command=self.add_line_mode).pack(
            side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(row, text="🗑 削除", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.clear_line).pack(side="left", expand=True, fill="x", padx=(3, 0))
        self.chk_replace = ctk.CTkCheckBox(panel, text="次に引く線で、選んだ測線を置き換える")
        self.chk_replace.pack(anchor="w", padx=6, pady=(4, 2))
        self.e_lname = ctk.CTkEntry(panel, placeholder_text="選んだ測線の名前を変える (Enter)")
        self.e_lname.pack(fill="x", padx=6, pady=(2, 2))
        self.e_lname.bind("<Return>", self.rename_line)

        self._label("③ 検出方法", bold=True)
        self.seg_detect = ctk.CTkSegmentedButton(panel, values=[DETECT_AUTO, DETECT_MANUAL], command=self.set_detect)
        self.seg_detect.set(DETECT_AUTO)
        self.seg_detect.pack(fill="x", padx=6, pady=(0, 2))
        self.detect_hint = ctk.CTkLabel(panel, text=DETECT_HINTS[DETECT_AUTO], justify="left", wraplength=250,
                                        font=ctk.CTkFont(size=12), text_color="gray60")
        self.detect_hint.pack(anchor="w", padx=6, pady=(0, 4))
        ctk.CTkLabel(panel, text="自動のときの設定", anchor="w", text_color="gray70",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=6, pady=(4, 0))
        self.e_band = self._entry("測線の太さ (mm)", "0.5")
        self.e_smooth = self._entry("平滑化 (mm)", "0.05")
        self.e_minring = self._entry("最小の年輪幅 (mm)", "0.3")
        self.e_sens = self._entry("検出の感度 (%)", "10")
        ctk.CTkLabel(self.panel, text="感度: 小さいほど細かい変化も拾う / 大きいほど濃い帯だけ", justify="left",
                     wraplength=250, font=ctk.CTkFont(size=11), text_color="gray60").pack(anchor="w", padx=6)
        ctk.CTkLabel(panel, text="境界の位置", anchor="w", text_color="gray70",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=6, pady=(6, 0))
        self.w_bmode = ctk.CTkOptionMenu(panel, values=BOUND_MODES, command=self.schedule)
        self.w_bmode.pack(fill="x", padx=6, pady=(0, 4))
        self.chk_invert = ctk.CTkCheckBox(panel, text="明暗を反転 (晩材が明るい画像)", command=self.schedule)
        self.chk_invert.pack(anchor="w", padx=6, pady=3)
        self.chk_first = ctk.CTkCheckBox(panel, text="中心から最初の境界までも数える", command=self.schedule)
        self.chk_first.select()
        self.chk_first.pack(anchor="w", padx=6, pady=3)
        self.chk_last = ctk.CTkCheckBox(panel, text="最後の境界から線の端までも数える", command=self.schedule)
        self.chk_last.select()
        self.chk_last.pack(anchor="w", padx=6, pady=3)
        self.e_year = self._entry("最外の年輪の年 (空欄可)", "", 80)

        self._label("④ 境界の修正", bold=True)
        ctk.CTkLabel(panel, justify="left", wraplength=250, font=ctk.CTkFont(size=12), text_color="gray70",
                     text="・「📍 境界」モード: 測線の上をクリックで追加、つかんで移動、Shift+クリックで削除\n"
                          "・下のグラフをクリック: 追加 (近くの境界をクリックすると削除)\n"
                          "  (グラフ下のズーム/移動ツールを使っている間は無効です)").pack(anchor="w", padx=6)
        self.chk_snap = ctk.CTkCheckBox(panel, text="クリック位置を近くの境界らしい位置へ補正")
        self.chk_snap.pack(anchor="w", padx=6, pady=(6, 2))
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(4, 2))
        ctk.CTkButton(row, text="🔄 自動検出を入れる", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.run_auto).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(row, text="↩ 元に戻す", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.undo).pack(side="left", expand=True, fill="x", padx=(3, 0))
        ctk.CTkButton(panel, text="🧹 境界をすべて消す", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.clear_bounds).pack(fill="x", padx=6, pady=(2, 2))

        self._label("⑤ 出力", bold=True)
        ctk.CTkLabel(panel, text="出力の形式", anchor="w", text_color="gray70",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=6)
        self.w_fmt = ctk.CTkOptionMenu(panel, values=OUT_FORMATS, command=self.on_fmt_change)
        self.w_fmt.pack(fill="x", padx=6, pady=(0, 2))
        self.chk_head = ctk.CTkCheckBox(panel, text="見出し行を付ける")
        self.chk_head.pack(anchor="w", padx=6, pady=(2, 4))
        self.w_fmt.set(F_TABLE_ONE)
        self.chk_head.select()
        self.stats = ctk.CTkLabel(panel, text="", justify="left", wraplength=250, font=ctk.CTkFont(size=12),
                                  text_color="gray70")
        self.stats.pack(anchor="w", padx=6, pady=(0, 4))
        ctk.CTkButton(panel, text="📤  表をコピー", height=36, fg_color="#2e8b57", hover_color="#256f46",
                      font=ctk.CTkFont(size=14, weight="bold"), command=self.copy_table).pack(fill="x", padx=6, pady=2)
        ctk.CTkButton(panel, text="💾  CSVで保存", height=32, command=self.save_csv).pack(fill="x", padx=6, pady=(2, 4))
        self.msg = ctk.CTkLabel(panel, text="", justify="left", wraplength=250, font=ctk.CTkFont(size=12))
        self.msg.pack(anchor="w", padx=6, pady=(2, 10))

        self._label("⑥ 精度向上のためのデータ", bold=True)
        ctk.CTkLabel(panel, justify="left", wraplength=250, font=ctk.CTkFont(size=12), text_color="gray70",
                     text="手で設定・確認した境界を保存しておくと、あとで検出の設定を最適化して、精度を上げられます。"
                          "保存は、ここで選んだときだけ行います。").pack(anchor="w", padx=6)
        self.chk_save = ctk.CTkCheckBox(panel, text="確定した境界をデータとして保存する", command=self.on_save_opt)
        if self.settings.get("save_data"):
            self.chk_save.select()
        self.chk_save.pack(anchor="w", padx=6, pady=(6, 2))
        self.chk_copyimg = ctk.CTkCheckBox(panel, text="画像のコピーも保存する", command=self._persist)
        if self.settings.get("copy_image", True):
            self.chk_copyimg.select()
        self.chk_copyimg.pack(anchor="w", padx=6, pady=2)
        ctk.CTkLabel(panel, text="メモ (樹種・撮影条件など)", anchor="w", text_color="gray70",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=6, pady=(4, 0))
        self.e_memo = ctk.CTkEntry(panel)
        self.e_memo.pack(fill="x", padx=6, pady=(0, 4))
        self.dir_lbl = ctk.CTkLabel(panel, text="", justify="left", wraplength=250, font=ctk.CTkFont(size=11),
                                    text_color="gray60")
        self.dir_lbl.pack(anchor="w", padx=6)
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(2, 2))
        ctk.CTkButton(row, text="📁 保存先を変える", height=28, fg_color="gray35", hover_color="gray25",
                      command=self.choose_train_dir).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(row, text="📂 開く", height=28, width=70, fg_color="gray35", hover_color="gray25",
                      command=self.open_train_dir).pack(side="left", padx=(3, 0))
        ctk.CTkButton(panel, text="💾  この測定をいま保存", height=32, command=lambda: self.save_sample(False)).pack(
            fill="x", padx=6, pady=(4, 2))
        self.train_info = ctk.CTkLabel(panel, text="", justify="left", wraplength=250, font=ctk.CTkFont(size=12),
                                       text_color="gray70")
        self.train_info.pack(anchor="w", padx=6, pady=(2, 2))
        ctk.CTkButton(panel, text="🎯  保存データで検出設定を最適化", height=34, fg_color="#7b5ea7",
                      hover_color="#654b8a", command=self.open_tune).pack(fill="x", padx=6, pady=(2, 12))
        self.refresh_train_info()

    # ---------- 共通
    def say(self, text, ok=None):
        color = self.m.OK if ok is True else self.m.NG if ok is False else "gray70"
        self.msg.configure(text=text, text_color=color)

    def on_show(self):
        self.schedule_render()

    def schedule(self, *_):
        if self._job is not None:
            try:
                self.app.after_cancel(self._job)
            except Exception:  # noqa: BLE001
                pass
        self._job = self.app.after(250, self._rerun)

    def _rerun(self):
        self._job = None
        self.analyze_all()

    def params(self):
        bm = self.w_bmode.get()
        return dict(
            band=num(self.e_band.get()) or 0.0, smooth=num(self.e_smooth.get()) or 0.0,
            min_ring=max(num(self.e_minring.get()) or 0.3, 1e-6), sens=num(self.e_sens.get()) or 10.0,
            mode="outer" if bm.startswith("外側") else "inner" if bm.startswith("内側") else "min",
            invert=bool(self.chk_invert.get()))

    @property
    def unit(self):
        return "mm" if self.px_per_mm else "px"

    @property
    def ppm(self):
        return self.px_per_mm or 1.0

    def set_mode(self, mode):
        self.mode = mode
        self.hint.configure(text=HINTS[mode])
        self.cv.configure(cursor="fleur" if mode == MODE_VIEW else "crosshair")

    # ---------- 画像の読み込み
    def open_image(self):
        home = Path.home()
        init = next((p for p in (home / "Pictures", home / "Documents", home) if p.exists()), home)
        path = filedialog.askopenfilename(
            title="年輪の画像を開く", initialdir=str(init),
            filetypes=[("画像", "*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.heic *.heif *.HEIC *.HEIF"),
                       ("すべてのファイル", "*.*")])
        if path:
            self.load_image_file(path)

    def load_image_file(self, path):
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = None  # ご自身のスキャン画像など、大きな画像も開けるようにする
        try:  # HEIC (iPhoneの写真など) も開けるようにする (pillow-heif が入っているときだけ)
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:  # noqa: BLE001
            pass
        try:
            im = Image.open(path)
            im.load()
            dpi = im.info.get("dpi")
            try:
                im = ImageOps.exif_transpose(im)
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            hint = "\nHEICは「🖼 画像変換」タブでPNGにするか、pillow-heif をインストールしてください" \
                if Path(path).suffix.lower() in (".heic", ".heif") else ""
            self.say(f"画像を開けませんでした: {e}{hint}", False)
            return
        self.set_image(im, Path(path).name, dpi)
        self.src_path = str(path)

    def paste_image(self):
        try:
            from PIL import ImageGrab
            im = ImageGrab.grabclipboard()
        except Exception:  # noqa: BLE001
            im = None
        if im is None or isinstance(im, list):
            self.say("クリップボードに画像がありません (画像をコピーしてから押してください)", False)
            return
        self.set_image(im, "クリップボードの画像", None)

    def set_image(self, im, name, dpi):
        self.img = im.convert("RGB") if im.mode not in ("RGB",) else im
        self.gray = to_gray(im)
        self.name = name
        self.src_path = None
        self.dpi = float(dpi[0]) if dpi and dpi[0] and dpi[0] > 1 else None
        self.scale_pts = self.line = self.res = None
        self.px_per_mm = None
        self.bounds, self.rows = [], []
        self.history, self._mark, self.edited = [], None, False
        self.lines, self.cur = [], -1
        self.refresh_line_list()
        self.scale_lbl.configure(text="未設定 (単位は px になります)")
        d = f" / DPI情報 {self.dpi:.0f} → {self.dpi / 25.4:.2f} px/mm" if self.dpi else ""
        self.info.configure(text=f"{name}\n{im.size[0]} × {im.size[1]} px{d}")
        self.fit_view()
        self._fit_pending = True
        self.schedule_render()
        self.fill_table()
        self.draw_plot()
        self.say("画像を開きました。①スケールバーをなぞり、②中心から外側へ測線を引いてください", True)
        self.seg.set(MODE_SCALE)
        self.set_mode(MODE_SCALE)

    # ---------- 表示 (拡大縮小・移動)
    def fit_view(self):
        if self.img is None:
            return
        cw, ch = max(self.cv.winfo_width(), 50), max(self.cv.winfo_height(), 50)
        iw, ih = self.img.size
        self.zoom = min(cw / iw, ch / ih) * 0.98
        self.ox = -(cw / self.zoom - iw) / 2
        self.oy = -(ch / self.zoom - ih) / 2

    def v2i(self, cx, cy):
        return self.ox + cx / self.zoom, self.oy + cy / self.zoom

    def i2v(self, ix, iy):
        return (ix - self.ox) * self.zoom, (iy - self.oy) * self.zoom

    def schedule_render(self):
        if self._render_job is None:
            self._render_job = self.app.after(20, self._render)

    def _render(self):
        from PIL import Image, ImageTk
        self._render_job = None
        cv = self.cv
        cv.delete("img")
        cw, ch = max(cv.winfo_width(), 10), max(cv.winfo_height(), 10)
        if self._fit_pending and self.img is not None and cw > 120 and ch > 120:
            self._fit_pending = False
            self.fit_view()
        if self.img is None:
            cv.delete("ov")
            cv.create_text(cw / 2, ch / 2, text=_T("「🖼 画像を開く」で年輪の画像を開いてください", "Open a tree-ring image"),
                           fill="#888888", font=("Segoe UI", 14), tags="img")
            return
        iw, ih = self.img.size
        x0, y0 = max(0, int(math.floor(self.ox))), max(0, int(math.floor(self.oy)))
        x1 = min(iw, int(math.ceil(self.ox + cw / self.zoom)))
        y1 = min(ih, int(math.ceil(self.oy + ch / self.zoom)))
        if x1 > x0 and y1 > y0:
            w, h = max(1, int(round((x1 - x0) * self.zoom))), max(1, int(round((y1 - y0) * self.zoom)))
            crop = self.img.crop((x0, y0, x1, y1)).resize(
                (w, h), Image.BILINEAR if self.zoom < 1 else Image.NEAREST)
            self._tk = ImageTk.PhotoImage(crop)
            cv.create_image(int(round((x0 - self.ox) * self.zoom)), int(round((y0 - self.oy) * self.zoom)),
                            anchor="nw", image=self._tk, tags="img")
            cv.tag_lower("img")
        self._draw_overlay()

    def on_wheel(self, e, direction=None):
        if self.img is None:
            return
        if direction is None:
            direction = 1 if e.delta > 0 else -1
        f = 1.25 if direction > 0 else 1 / 1.25
        ix, iy = self.v2i(e.x, e.y)
        self.zoom = min(max(self.zoom * f, 0.02), 40.0)
        self.ox, self.oy = ix - e.x / self.zoom, iy - e.y / self.zoom
        self.schedule_render()

    def on_pan_start(self, e):
        self._pan = (e.x, e.y, self.ox, self.oy)

    def on_pan_move(self, e):
        if self._pan is None:
            return
        x0, y0, ox, oy = self._pan
        self.ox, self.oy = ox - (e.x - x0) / self.zoom, oy - (e.y - y0) / self.zoom
        self.schedule_render()

    # ---------- 左ボタン: 表示モードは移動、スケール/測線はドラッグで線を引く
    def on_press(self, e):
        if self.img is None:
            return
        if self.mode == MODE_VIEW:
            self.on_pan_start(e)
        elif self.mode == MODE_MARK:
            self._mark_press(e)
        else:
            self._drag = self._cur = self.v2i(e.x, e.y)

    def on_motion(self, e):
        if self.img is None:
            return
        if self.mode == MODE_VIEW:
            self.on_pan_move(e)
        elif self.mode == MODE_MARK:
            self._mark_move(e)
        elif self._drag is not None:
            self._cur = self.v2i(e.x, e.y)
            self._draw_overlay()

    def on_release(self, e):
        if self.mode == MODE_MARK:
            self._mark_release(e)
            return
        if self.img is None or self.mode == MODE_VIEW or self._drag is None:
            self._pan = None
            return
        p0, p1 = self._drag, self.v2i(e.x, e.y)
        self._drag = self._cur = None
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 5:
            self.say("短すぎます。ドラッグして線を引いてください", False)
            self._draw_overlay()
            return
        if self.mode == MODE_SCALE:
            self.scale_pts = [p0, p1]
            self.apply_scale_mm()
        else:
            if bool(self.chk_replace.get()) and 0 <= self.cur < len(self.lines):
                self.line = [p0, p1]  # 選んだ測線を、新しく引いた線で置き換える
                self.history = []
                self.chk_replace.deselect()
            else:
                self._new_line(p0, p1)  # 新しい測線として追加する
            self.analyze(reset=True)
            self.refresh_line_list()

    # ---------- スケール
    def apply_scale_mm(self):
        if not self.scale_pts:
            self.say("先にスケールバーをなぞってください (📏スケール設定モード)", False)
            return
        mm = num(self.e_mm.get())
        if not mm or mm <= 0:
            self.say("スケールの実際の長さ (mm) を入力してください", False)
            return
        (x0, y0), (x1, y1) = self.scale_pts
        dist = math.hypot(x1 - x0, y1 - y0)
        self._set_ppm(dist / mm, f"なぞった長さ {dist:.1f} px = {mm:g} mm")
        if self.zoom < 1.0:
            self.say(self.msg.cget("text") + "\n※画像を拡大してなぞると、スケールがより正確になります (1 画面ピクセルの誤差が小さくなります)", True)

    def apply_dpi(self):
        v = num(self.e_ppm.get())
        if v and v > 0:  # 入力欄に px/mm があれば、それを優先する
            self._set_ppm(v, "px/mm を直接入力")
            return
        if not self.dpi:
            self.say("画像にDPI情報がありません。px/mm を直接入力するか、スケールバーをなぞってください", False)
            return
        self._set_ppm(self.dpi / 25.4, f"DPI {self.dpi:.0f} から")

    def _set_ppm(self, ppm, how):
        old = self.ppm
        self.px_per_mm = float(ppm)
        if self.detect == DETECT_MANUAL and old != self.ppm:  # 打った境界は、画像上の同じ位置を指したままにする
            self._store()
            for L in self.lines:
                L["bounds"] = [b * old / self.ppm for b in L["bounds"]]
            if 0 <= self.cur < len(self.lines):
                self.bounds = list(self.lines[self.cur]["bounds"])
        self.scale_lbl.configure(text=f"{ppm:.3f} px/mm  ({how})", text_color=self.m.OK)
        self.say(f"スケールを設定しました: 1 mm = {ppm:.2f} px", True)
        self.analyze_all()
        self._draw_overlay()

    # ---------- 解析
    def clear_line(self):
        """選んでいる測線を削除する"""
        if not (0 <= self.cur < len(self.lines)):
            return
        self._store()
        name = self.lines[self.cur]["name"]
        del self.lines[self.cur]
        i = min(self.cur, len(self.lines) - 1)
        self.cur = -1  # 削除した測線に、状態を書き戻さないようにする
        self._load(i)
        self.refresh_outputs()
        self.say(f"{name} を削除しました", True)

    # ---------- 複数の測線
    def _store(self):
        """いま選んでいる測線の状態を、一覧に書き戻す"""
        if 0 <= self.cur < len(self.lines):
            self.lines[self.cur].update(line=self.line, res=self.res, bounds=self.bounds, edited=self.edited,
                                        rows=self.rows, history=self.history)

    def _load(self, i):
        """i 番目の測線を、選んだ状態にする (-1 なら、何も選ばない)"""
        self._store()
        self.cur = i
        if 0 <= i < len(self.lines):
            L = self.lines[i]
            self.line, self.res, self.bounds, self.edited = L["line"], L["res"], L["bounds"], L["edited"]
            self.rows, self.history = L["rows"], L["history"]
        else:
            self.cur = -1
            self.line = self.res = None
            self.bounds, self.rows, self.history, self.edited = [], [], [], False

    def _new_line(self, p0, p1):
        names = {L["name"] for L in self.lines}
        n = len(self.lines) + 1
        while f"測線{n}" in names:
            n += 1
        self._store()
        self.lines.append(dict(name=f"測線{n}", line=[p0, p1], res=None, bounds=[], edited=False, rows=[], history=[]))
        self._load(len(self.lines) - 1)

    def add_line_mode(self):
        self.seg.set(MODE_LINE)
        self.set_mode(MODE_LINE)
        self.chk_replace.deselect()
        self.say("画像の上で、年輪の中心から外側へドラッグして、新しい測線を引いてください", True)

    def rename_line(self, *_):
        name = self.e_lname.get().strip()
        if name and 0 <= self.cur < len(self.lines):
            self.lines[self.cur]["name"] = name
            self.e_lname.delete(0, "end")
            self.refresh_line_list()
            self.draw_plot()
            self._draw_overlay()
            self.fill_summary()

    def refresh_line_list(self):
        self._store()
        t = self.lines_tree
        t.delete(*t.get_children())
        for i, L in enumerate(self.lines):
            t.insert("", "end", iid=f"L{i}", values=(
                L["name"], f"{L['res']['length']:.1f}" if L.get("res") else "-", len(L["bounds"])))
        if 0 <= self.cur < len(self.lines):
            t.selection_set(f"L{self.cur}")

    def on_line_select(self, *_):
        sel = self.lines_tree.selection()
        if not sel:
            return
        i = int(sel[0][1:])
        if i == self.cur or i >= len(self.lines):
            return
        self._load(i)
        self.refresh_outputs()

    def _any_edited(self):
        self._store()
        return any(L["edited"] and L["bounds"] for L in self.lines)

    def analyze_all(self):
        """すべての測線を、いまの設定で解析し直す (自動: 境界も検出し直す / 手動: 打った境界はそのまま)"""
        if self.img is None or not self.lines:
            return
        if len(self.lines) == 1:
            self.analyze()
            return
        self._store()
        cur = self.cur
        for i in range(len(self.lines)):
            self._load(i)
            self.analyze(redraw=False, quiet=True)
        self._load(cur)
        self.refresh_outputs()
        total = sum(len(L["bounds"]) for L in self.lines)
        self.say(f"{len(self.lines)} 本の測線を解析しました (境界 合計 {total} 本)", self.px_per_mm is not None)

    def analyze(self, reset=False, redraw=True, quiet=False):
        """測線の明るさを調べ直す。自動: 境界も検出し直す / 手動: 打った境界はそのまま (reset=新しい測線)"""
        if self.img is None or self.line is None:
            return
        try:
            self.res = analyze_line(self.gray, self.line[0], self.line[1], self.ppm, self.params())
        except Exception as e:  # noqa: BLE001
            self.m.log_update_error("ring_tool.analyze", traceback.format_exc())
            self.say(f"解析できませんでした: {e}", False)
            return
        extra = "" if self.px_per_mm else " (スケール未設定のため、単位は px です)"
        if self.detect == DETECT_AUTO:
            self.bounds = list(self.res["bounds"])
            self.edited = False
            self.refresh_outputs() if redraw else self.compute_rows()
            if not quiet:
                self.say(f"境界を {len(self.bounds)} 本検出しました{extra}", self.px_per_mm is not None)
        else:
            L = self.res["length"]
            self.bounds = [] if reset else [b for b in self.bounds if 0 <= b <= L]
            self.refresh_outputs() if redraw else self.compute_rows()
            if reset and not quiet:
                self.say("測線を引きました。「📍 境界」モードで、境界を打ってください" + extra, self.px_per_mm is not None)

    # ---------- 検出方法 (自動 / 手動) と、境界の編集
    def set_detect(self, mode):
        if mode == self.detect:
            return
        if mode == DETECT_AUTO and self._any_edited():
            if not messagebox.askyesno("自動に切り替え", "自動検出に切り替えると、手で打った境界は消えます。よろしいですか?"):
                self.seg_detect.set(DETECT_MANUAL)
                return
        self.detect = mode
        self.detect_hint.configure(text=DETECT_HINTS[mode])
        if self.res is None:
            return
        if mode == DETECT_AUTO:
            self.history = []
            self.analyze_all()
        else:
            self.say("手動に切り替えました。いまの境界はそのまま残っています (「🧹 境界をすべて消す」で空にできます)", True)

    def push_history(self):
        self.history.append(list(self.bounds))
        del self.history[:-50]

    def run_auto(self):
        """自動検出の結果を、境界として入れる (手動のときは、打ち始める前の候補として使える)"""
        if self.res is None:
            self.say("先に測線を引いてください", False)
            return
        self.push_history()
        self.bounds = list(self.res["bounds"])
        self.edited = False
        self.refresh_outputs()
        self.say(f"自動検出の結果を入れました: 境界 {len(self.bounds)} 本", True)

    def undo(self):
        if not self.history:
            self.say("元に戻せる操作がありません", False)
            return
        self.bounds = self.history.pop()
        self.edited = True
        self.refresh_outputs()
        self.say("1つ前の状態に戻しました", True)

    def clear_bounds(self):
        if not self.bounds:
            return
        self.push_history()
        self.bounds = []
        self.edited = True
        self.refresh_outputs()
        self.say("境界をすべて消しました (「↩ 元に戻す」で戻せます)", True)

    def project(self, ix, iy):
        """画像上の点を測線に垂直に下ろした位置 (測線の始点からの距離 mm/px) と、線からの距離 (px)"""
        (x0, y0), (x1, y1) = self.line
        L = math.hypot(x1 - x0, y1 - y0)
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        dx, dy = ix - x0, iy - y0
        return (dx * ux + dy * uy) / self.ppm, abs(-dx * uy + dy * ux)

    def _mark_pos(self, e):
        ix, iy = self.v2i(e.x, e.y)
        b, d = self.project(ix, iy)
        return b, d, self.res["length"]

    def _mark_press(self, e):
        if self.line is None or self.res is None:
            self.say("先に「✏ 測線」モードで、中心から外側へ測線を引いてください", False)
            return
        b, d, L = self._mark_pos(e)
        if d * self.zoom > 90 or b < -0.02 * L or b > 1.02 * L:
            self.say("測線の近くをクリックしてください (測線の上から、画面で90px以内)", False)
            return
        b = min(max(b, 0.0), L)
        view_per_unit = self.ppm * self.zoom  # 測線上の 1 mm (px) が、画面で何pxか
        near = sorted((abs(bd - b) * view_per_unit, i) for i, bd in enumerate(self.bounds))
        near = [t for t in near if t[0] <= 6]  # 画面で6px以内の境界は「つかむ」、それより離れていれば「追加」
        if near and bool(getattr(e, "state", 0) & 0x1):  # Shift+クリック = 削除
            self.push_history()
            self.bounds.pop(near[0][1])
            self.edited = True
            self.refresh_outputs()
            self.say("境界を削除しました", True)
            return
        if near:  # 境界の近く = つかんで移動する
            self._mark = dict(idx=near[0][1], moved=False, before=list(self.bounds))
        else:  # 何もない所 = 追加して、そのまま動かせるようにする
            before = list(self.bounds)
            nb = self.snap(b, self.params()) if self.chk_snap.get() else b
            self.bounds.append(nb)
            self._mark = dict(idx=len(self.bounds) - 1, moved=False, before=before)
            self.edited = True
            self._draw_overlay()

    def _mark_move(self, e):
        if not self._mark or self.line is None:
            return
        b, _, L = self._mark_pos(e)
        self.bounds[self._mark["idx"]] = min(max(b, 0.0), L)
        self._mark["moved"] = True
        self._draw_overlay()

    def _mark_release(self, e):
        mk, self._mark = self._mark, None
        if not mk:
            return
        i = mk["idx"]
        if mk["moved"] and self.chk_snap.get():
            self.bounds[i] = self.snap(self.bounds[i], self.params())
        if mk["moved"] or len(self.bounds) != len(mk["before"]):  # 実際に変えたときだけ、履歴に残して「修正した」扱いにする
            self.history.append(mk["before"])
            del self.history[:-50]
            self.edited = True
        self.bounds = sorted(self.bounds)
        self.refresh_outputs()
        self.say(f"境界 {len(self.bounds)} 本", True)

    def compute_rows(self):
        year = num(self.e_year.get())
        self.rows = ring_table(self.bounds, self.res["length"] if self.res else 0.0,
                               bool(self.chk_first.get()), bool(self.chk_last.get()),
                               int(year) if year is not None else None)

    def refresh_outputs(self):
        self.compute_rows()
        self.fill_table()
        self.draw_plot()
        self._draw_overlay()
        self.refresh_line_list()
        self.fill_summary()

    def fill_table(self):
        self.tree.delete(*self.tree.get_children())
        for r in self.rows:
            self.tree.insert("", "end", iid=f"r{r['no']}", values=(
                r["no"], "" if r["year"] is None else r["year"], f"{r['a']:.3f}", f"{r['b']:.3f}",
                f"{r['w']:.3f}", r["note"]))
        full = [r["w"] for r in self.rows if "端" not in r["note"]]
        if full:
            self.stats.configure(text=f"年輪 {len(self.rows)} 本 (端を除く {len(full)} 本)\n"
                                      f"平均 {np.mean(full):.3f} / 最小 {min(full):.3f} / 最大 {max(full):.3f} {self.unit}")
        else:
            self.stats.configure(text="")

    # ---------- 測線の上のグラフ
    def draw_plot(self):
        dark = self.ctk.get_appearance_mode() == "Dark"
        fg = "#e6e6e6" if dark else "#222222"
        self.fig.clear()
        self.fig.set_facecolor("#2b2b2b" if dark else "#ebebeb")
        res = self.res
        if res is None:
            ax = self.fig.add_subplot(111)
            ax.set_facecolor("#1f1f1f" if dark else "#ffffff")
            ax.tick_params(colors=fg)
            ax.set_title(_T("測線を引くと、明るさのグラフと年輪幅が出ます", "Draw a line to see the profile"), color=fg)
            self.canvas.draw_idle()
            return
        ax = self.fig.add_subplot(211)
        ax2 = self.fig.add_subplot(212)
        self.ax_prof = ax
        for a in (ax, ax2):
            a.set_facecolor("#1f1f1f" if dark else "#ffffff")
            a.tick_params(colors=fg, labelsize=9)
            a.grid(True, color="#888888", alpha=0.3, linewidth=0.6)
            for sp in a.spines.values():
                sp.set_color("#777777")
        orange = "#ff9f43" if dark else "#d35400"
        ax.plot(res["x"], res["raw"], color="#888888", lw=0.7, alpha=0.7, label=_T("明るさ", "Brightness"))
        ax.plot(res["x"], res["ys"], color="#4da3ff" if dark else "#2f80ed", lw=1.3, label=_T("平滑化", "Smoothed"))
        for k, b in enumerate(self.bounds):
            ax.axvline(b, color=orange, lw=1.0, alpha=0.9, label=_T("境界", "Boundary") if k == 0 else None)
        ax.set_xlim(res["x"][0], res["x"][-1])
        ax.set_ylabel(_T("明るさ", "Brightness"), color=fg, fontsize=9)
        nm = self.lines[self.cur]["name"] if 0 <= self.cur < len(self.lines) else ""
        ax.set_title((nm + "  " if nm else "") + _T("明るさ (クリックで境界を追加/削除)", "Profile (click: add/remove)"),
                     color=fg, fontsize=9)
        ax.legend(loc="upper right", fontsize=8, facecolor="#333333" if dark else "#ffffff",
                  edgecolor="#777777", labelcolor=fg, framealpha=0.85, ncol=3)
        if self.rows:
            xs = [r["no"] for r in self.rows]
            ws = [r["w"] for r in self.rows]
            cols = ["#888888" if "端" in r["note"] else "#4da3ff" for r in self.rows]
            ax2.bar(xs, ws, color=cols, width=0.8)
            if any(r["year"] is not None for r in self.rows):
                step = max(1, len(xs) // 6)
                ax2.set_xticks(xs[::step])
                ax2.set_xticklabels([self.rows[i - 1]["year"] for i in xs[::step]], fontsize=8)
        ax2.set_xlabel(_T(f"年輪の番号 (中心から) / 位置は {self.unit}", "Ring number"), color=fg, fontsize=9)
        ax2.set_ylabel(_T(f"年輪幅 ({self.unit})", "Width"), color=fg, fontsize=9)
        try:
            self.fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass
        self.canvas.draw_idle()
        try:
            self.toolbar.update()
        except Exception:  # noqa: BLE001
            pass

    def on_plot_click(self, event):
        """グラフのクリックで、境界を追加 (近くに境界があれば削除)"""
        if self.res is None or event.button != 1 or event.xdata is None:
            return
        if getattr(self, "ax_prof", None) is None or event.inaxes is not self.ax_prof:
            return
        if getattr(self.toolbar, "mode", "") not in ("", None) and str(self.toolbar.mode) != "":
            return  # ズーム・移動ツールを使っている間は編集しない
        c = self.params()
        x = float(event.xdata)
        tol = max(0.4 * c["min_ring"], 3 * self.res["dx"])
        near = [b for b in self.bounds if abs(b - x) <= tol]
        self.push_history()
        if near:
            self.bounds.remove(min(near, key=lambda b: abs(b - x)))
            self.say("境界を削除しました", True)
        else:
            self.bounds = sorted(self.bounds + [self.snap(x, c) if self.chk_snap.get() else x])
            self.say("境界を追加しました", True)
        self.edited = True
        self.refresh_outputs()

    def snap(self, x, c):
        """クリックした位置を、近くの境界らしい位置 (急な変化・谷) に寄せる"""
        res = self.res
        xs, ys, dx = res["x"], res["ys"], res["dx"]
        half = max(2, int(round(0.4 * c["min_ring"] / dx)))
        i = int(np.clip(round((x - xs[0]) / dx), 0, len(xs) - 1))
        lo, hi = max(0, i - half), min(len(xs), i + half + 1)
        if hi - lo < 3:
            return x
        g = np.gradient(ys, xs)
        if c["mode"] == "outer":
            return float(xs[lo + int(np.argmax(g[lo:hi]))])
        if c["mode"] == "inner":
            return float(xs[lo + int(np.argmin(g[lo:hi]))])
        return float(xs[lo + int(np.argmin(ys[lo:hi]))])

    # ---------- 画像の上の表示
    def _draw_overlay(self):
        cv = self.cv
        cv.delete("ov")
        if self.img is None:
            return

        def v(p):
            return self.i2v(p[0], p[1])

        if self.scale_pts:
            a, b = v(self.scale_pts[0]), v(self.scale_pts[1])
            cv.create_line(*a, *b, fill="#00e5ff", width=2, tags="ov")
            for p in (a, b):
                cv.create_oval(p[0] - 4, p[1] - 4, p[0] + 4, p[1] + 4, outline="#00e5ff", width=2, tags="ov")
            if self.px_per_mm:
                cv.create_text((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - 12, fill="#00e5ff",
                               text=f"{num(self.e_mm.get()) or 0:g} mm", tags="ov", font=("Segoe UI", 10, "bold"))
        if self._drag is not None and self._cur is not None:
            col = "#00e5ff" if self.mode == MODE_SCALE else "#ff5252"
            cv.create_line(*v(self._drag), *v(self._cur), fill=col, width=2, dash=(4, 3), tags="ov")
        self._store()
        for i, L in enumerate(self.lines):  # 選んでいない測線は、色を変えて、細く表示する
            if i == self.cur or not L.get("line"):
                continue
            col = LINE_COLORS[i % len(LINE_COLORS)]
            (qx0, qy0), (qx1, qy1) = L["line"]
            qa, qb = v((qx0, qy0)), v((qx1, qy1))
            cv.create_line(*qa, *qb, fill=col, width=1, tags="ov")
            cv.create_text(qa[0] + 12, qa[1] - 12, text=L["name"], fill=col, anchor="w", tags="ov",
                           font=("Segoe UI", 9, "bold"))
            ql = math.hypot(qx1 - qx0, qy1 - qy0)
            qux, quy = (qx1 - qx0) / ql, (qy1 - qy0) / ql
            for bd in L["bounds"]:
                px, py = v((qx0 + qux * bd * self.ppm, qy0 + quy * bd * self.ppm))
                cv.create_line(px + quy * 6, py - qux * 6, px - quy * 6, py + qux * 6, fill=col, width=1, tags="ov")
        if self.line:
            a, b = v(self.line[0]), v(self.line[1])
            cv.create_line(*a, *b, fill="#ff5252", width=2, tags="ov")
            if 0 <= self.cur < len(self.lines):
                cv.create_text(a[0] + 12, a[1] - 12, text=self.lines[self.cur]["name"], fill="#ff5252", anchor="w",
                               tags="ov", font=("Segoe UI", 10, "bold"))
            cv.create_line(a[0] - 8, a[1], a[0] + 8, a[1], fill="#ff5252", width=2, tags="ov")
            cv.create_line(a[0], a[1] - 8, a[0], a[1] + 8, fill="#ff5252", width=2, tags="ov")
            (x0, y0), (x1, y1) = self.line
            L = math.hypot(x1 - x0, y1 - y0)
            ux, uy = (x1 - x0) / L, (y1 - y0) / L
            sel = self.tree.selection()
            sel_no = int(sel[0][1:]) if sel else None
            for k, bd in enumerate(self.bounds):
                px, py = v((x0 + ux * bd * self.ppm, y0 + uy * bd * self.ppm))
                nx, ny = -uy, ux
                cv.create_line(px - nx * 9, py - ny * 9, px + nx * 9, py + ny * 9, fill="#ffd54f", width=2, tags="ov")
                if self.mode == MODE_MARK:
                    cv.create_oval(px - 4, py - 4, px + 4, py + 4, outline="#ffd54f", fill="#1b1b1b", width=2, tags="ov")
            # 選んだ年輪の範囲を太く表示
            if sel_no is not None and 1 <= sel_no <= len(self.rows):
                r = self.rows[sel_no - 1]
                s = v((x0 + ux * r["a"] * self.ppm, y0 + uy * r["a"] * self.ppm))
                t = v((x0 + ux * r["b"] * self.ppm, y0 + uy * r["b"] * self.ppm))
                cv.create_line(*s, *t, fill="#69f0ae", width=5, tags="ov")

    # ---------- 出力
    def table_rows(self):
        head = ["番号", "年", f"内側の境界({self.unit})", f"外側の境界({self.unit})", f"年輪幅({self.unit})", "備考"]
        rows = [head]
        for r in self.rows:
            rows.append([r["no"], "" if r["year"] is None else r["year"], round(r["a"], 5), round(r["b"], 5),
                         round(r["w"], 5), r["note"]])
        return rows

    def on_fmt_change(self, fmt):
        """形式を選んだら、見出し行の初期値をその形式に合わせる (あとから変えられます)"""
        (self.chk_head.select if HEAD_DEFAULT.get(fmt) else self.chk_head.deselect)()

    def _line_rows(self):
        self._store()
        return [(L["name"], L["rows"]) for L in self.lines if L["rows"]]

    @staticmethod
    def mean_widths(per_line):
        """年輪の番号 (中心から数えて何本目) ごとに、全測線の年輪幅の平均を出す。端の不完全な年輪は、平均に入れない。"""
        n = max((len(r) for _, r in per_line), default=0)
        out = []
        for k in range(n):
            v = [rows[k]["w"] for _, rows in per_line if k < len(rows) and "端" not in rows[k]["note"]]
            out.append(float(np.mean(v)) if v else None)
        return out

    def output_rows(self):
        """選んだ「出力の形式」に従って、クリップボード・CSV に出す行を作る"""
        per = self._line_rows()
        if not per:
            return []
        fmt, head, u = self.w_fmt.get(), bool(self.chk_head.get()), self.unit

        def r5(x):
            return round(float(x), 5)

        if fmt == F_TABLE_ONE:
            rows = self.table_rows()
            return rows if head else rows[1:]
        if fmt == F_TABLE_ALL:
            rows = [["測線", "番号", "年", f"内側の境界({u})", f"外側の境界({u})", f"年輪幅({u})", "備考"]] if head else []
            for name, rs in per:
                for r in rs:
                    rows.append([name, r["no"], "" if r["year"] is None else r["year"], r5(r["a"]), r5(r["b"]),
                                 r5(r["w"]), r["note"]])
            return rows
        if fmt == F_WIDTH_SIDE:  # 1測線 = 1列
            n = max(len(rs) for _, rs in per)
            rows = [[name for name, _ in per]] if head else []
            for k in range(n):
                rows.append([r5(rs[k]["w"]) if k < len(rs) else "" for _, rs in per])
            return rows
        if fmt == F_WIDTH_STACK:  # 全測線を縦に1列
            rows = [[f"年輪幅({u})"]] if head else []
            for _, rs in per:
                rows += [[r5(r["w"])] for r in rs]
            return rows
        if fmt == F_WIDTH_MEAN:  # 全測線の平均を1列
            rows = [[f"平均年輪幅({u})"]] if head else []
            rows += [[r5(m) if m is not None else ""] for m in self.mean_widths(per)]
            return rows
        rows = [[f"年輪幅({u})"]] if head else []  # F_WIDTH_ONE: 選んだ測線を1列
        rows += [[r5(r["w"])] for r in self.rows]
        return rows

    def _output_ready(self):
        rows = self.output_rows()
        body = rows[1:] if (rows and self.chk_head.get()) else rows  # 見出しは、どの形式でも1行
        if not body:
            self.say("出力できる年輪がありません。画像を開いて、測線を引いてください (選んだ測線に年輪がないときは、別の測線を選ぶか、形式を変えてください)", False)
            return None
        return rows

    def copy_table(self):
        rows = self._output_ready()
        if rows is None:
            return
        text = "\n".join("\t".join(str(c) for c in r) for r in rows)
        self.app.clipboard_clear()
        self.app.clipboard_append(text)
        self.app.update()
        ncol = max(len(r) for r in rows)
        self.say(f"コピーしました: {len(rows)} 行 × {ncol} 列\n形式: {self.w_fmt.get()}\nExcelに貼り付けてください", True)
        self._after_export()

    def save_csv(self):
        rows = self._output_ready()
        if rows is None:
            return
        api = getattr(self.app, "csv_api", None)
        stem = Path(self.name).stem or "rings"
        try:
            if api:  # CSV設定 (区切り・小数点・文字コード) に従う
                path = filedialog.asksaveasfilename(
                    title="CSVで保存", defaultextension=".csv", initialfile=f"{stem}_rings.csv",
                    filetypes=[("CSV", "*.csv"), ("すべてのファイル", "*.*")])
                if not path:
                    return
                api["write"](path, rows)
            else:
                import csv
                path = filedialog.asksaveasfilename(
                    title="CSVで保存", defaultextension=".csv", initialfile=f"{stem}_rings.csv",
                    filetypes=[("CSV", "*.csv")])
                if not path:
                    return
                with open(path, "w", newline="", encoding="utf-8-sig") as f:
                    csv.writer(f).writerows(rows)
            self.say(f"CSVに保存しました ({len(rows)} 行 × {max(len(r) for r in rows)} 列)\n形式: {self.w_fmt.get()}\n{path}", True)
            self._after_export()
        except Exception as e:  # noqa: BLE001
            self.m.log_update_error("ring_tool.save_csv", traceback.format_exc())
            self.say(f"保存に失敗しました: {e}", False)

    # ---------- 全測線のまとめの表
    def on_tbl_view(self, view):
        show_all = view == "全測線のまとめ"
        for w_ in self._tbl_main:
            w_.grid_remove() if show_all else w_.grid()
        for w_ in self._tbl_all:
            w_.grid() if show_all else w_.grid_remove()
        self.fill_summary()

    def fill_summary(self):
        t = self.tree_all
        per = self._line_rows()
        cols = ["no", "year"] + [f"l{i}" for i in range(len(per))] + ["mean"]
        t.configure(columns=cols)
        t.delete(*t.get_children())
        for c, h, w in ([("no", "番号", 42), ("year", "年", 52)]
                        + [(f"l{i}", name, 74) for i, (name, _) in enumerate(per)] + [("mean", "平均", 74)]):
            t.heading(c, text=h)
            t.column(c, width=w, anchor="center", stretch=False)
        if not per:
            return
        means = self.mean_widths(per)
        longest = max(per, key=lambda x: len(x[1]))[1]
        for k in range(len(means)):
            vals = [k + 1, longest[k]["year"] if longest[k]["year"] is not None else ""]
            for _, rs in per:
                vals.append(("" if k >= len(rs) else f"{rs[k]['w']:.3f}" + ("*" if "端" in rs[k]["note"] else "")))
            vals.append("" if means[k] is None else f"{means[k]:.3f}")
            t.insert("", "end", values=vals)

    # ---------- 精度向上のためのデータ (保存)
    def _persist(self):
        self.settings = dict(save_data=bool(self.chk_save.get()), copy_image=bool(self.chk_copyimg.get()),
                             train_dir=None if self.train_dir == default_train_dir() else str(self.train_dir))
        save_settings(self.settings)

    def on_save_opt(self):
        self._persist()
        if self.chk_save.get():
            self.say("確定した境界をデータとして保存します (「表をコピー」「CSVで保存」を押したとき、または「💾 この測定をいま保存」)", True)
        else:
            self.say("データの保存をやめました (保存済みのデータは残っています)", True)

    def choose_train_dir(self):
        d = filedialog.askdirectory(title="精度向上用データの保存先フォルダ", initialdir=str(self.train_dir.parent
                                    if self.train_dir.parent.exists() else Path.home()))
        if d:
            self.train_dir = Path(d)
            self._persist()
            self.refresh_train_info()

    def open_train_dir(self):
        self.train_dir.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(self.train_dir))  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(self.train_dir)])
            else:
                subprocess.Popen(["xdg-open", str(self.train_dir)])
        except Exception:  # noqa: BLE001
            pass

    def refresh_train_info(self):
        self.dir_lbl.configure(text=f"保存先: {self.train_dir}")
        n = len(list((self.train_dir / "samples").glob("*.json"))) if (self.train_dir / "samples").is_dir() else 0
        self.train_info.configure(text=f"保存済みのデータ: {n} 件" if n else "保存済みのデータはまだありません")

    def _image_hash(self):
        """画像を見分けるための指紋 (同じ画像・同じ測線の保存を、上書きにするため)"""
        key = (self.src_path, self.img.size if self.img else None)
        if self._hash_cache and self._hash_cache[0] == key:
            return self._hash_cache[1]
        h = hashlib.sha1()
        try:
            if self.src_path and Path(self.src_path).exists():
                with open(self.src_path, "rb") as f:
                    h.update(f.read(64 * 1024 * 1024))
            else:
                h.update(self.img.tobytes()[:8 * 1024 * 1024])
        except Exception:  # noqa: BLE001
            h.update(repr(key).encode())
        self._hash_cache = (key, h.hexdigest())
        return self._hash_cache[1]

    def make_record(self):
        res, params = self.res, self.params()
        (x0, y0), (x1, y1) = self.line
        sha = self._image_hash()
        key = (sha, round(x0), round(y0), round(x1), round(y1))
        if self.edited:
            source = "manual" if self.detect == DETECT_MANUAL else "auto_edited"
        else:
            source = "auto_confirmed"  # 自動検出の結果を、人が確認して確定した
        prof = res["prof"]
        rec = dict(
            schema=SCHEMA, saved_at=datetime.datetime.now().isoformat(timespec="seconds"),
            image=dict(name=self.name, width=self.img.size[0], height=self.img.size[1], dpi=self.dpi, sha1=sha),
            scale=dict(px_per_mm=self.px_per_mm, points=[list(p) for p in self.scale_pts] if self.scale_pts else None,
                       length_mm=num(self.e_mm.get())),
            line=dict(p0=[x0, y0], p1=[x1, y1], length_px=math.hypot(x1 - x0, y1 - y0),
                      length_mm=res["length"] if self.px_per_mm else None),
            params=dict(band_mm=params["band"], smooth_mm=params["smooth"], min_ring_mm=params["min_ring"],
                        sens_pct=params["sens"], bound_mode=params["mode"], invert=params["invert"]),
            detect_mode="auto" if self.detect == DETECT_AUTO else "manual", source=source,
            include_first=bool(self.chk_first.get()), include_last=bool(self.chk_last.get()),
            bounds_mm=[round(b, 5) for b in sorted(self.bounds)],
            auto_bounds_mm=[round(b, 5) for b in res["bounds"]],
            memo=self.e_memo.get().strip(),
            profile=dict(step_px=1.0, unit="brightness 0-255 before invert", values=[round(float(v), 2) for v in prof]))
        return rec, key

    def save_sample(self, auto=False):
        """いまの測定 (画像・測線・スケール・確定した境界・測線上の明るさ) を、精度向上用のデータとして保存する"""
        if self.res is None or self.line is None or not self.bounds:
            if not auto:
                self.say("保存できる境界がありません (測線を引いて、境界を設定してください)", False)
            return False
        try:
            rec, key = self.make_record()
            folder = self.train_dir
            (folder / "samples").mkdir(parents=True, exist_ok=True)
            stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in (Path(self.name).stem or "image"))[:40]
            sid = self._sample_ids.get(key)
            if sid is None:  # 同じ秒に複数の測線を保存しても、IDが重ならないようにする
                base = f"{stem}_{datetime.datetime.now():%Y%m%d_%H%M%S}"
                sid, k = base, 2
                while sid in self._sample_ids.values() or (folder / "samples" / f"{sid}.json").exists():
                    sid = f"{base}_{k}"
                    k += 1
                self._sample_ids[key] = sid
            rec["id"] = sid
            if 0 <= self.cur < len(self.lines):
                rec["line_name"] = self.lines[self.cur]["name"]
            rec["image"]["copied_as"] = None
            if self.chk_copyimg.get():  # 同じ画像は、測線がいくつあっても1回だけ保存する (画像の指紋で見分ける)
                (folder / "images").mkdir(exist_ok=True)
                if self.src_path and Path(self.src_path).exists():
                    dest = folder / "images" / f"{stem}_{rec['image']['sha1'][:8]}{Path(self.src_path).suffix.lower()}"
                    if not dest.exists():
                        shutil.copy2(self.src_path, dest)
                else:
                    dest = folder / "images" / f"{stem}_{rec['image']['sha1'][:8]}.png"
                    if not dest.exists():
                        self.img.save(dest, "PNG")
                rec["image"]["copied_as"] = f"images/{dest.name}"
            (folder / "samples" / f"{sid}.json").write_text(
                json.dumps(rec, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            self.refresh_train_info()
            if not auto:
                self.say(f"精度向上用のデータとして保存しました (境界 {len(self.bounds)} 本・{rec['source']})\n{folder}", True)
            return True
        except Exception as e:  # noqa: BLE001
            self.m.log_update_error("ring_tool.save_sample", traceback.format_exc())
            self.say(f"データの保存に失敗しました: {e}", False)
            return False

    def _after_export(self):
        """保存を選んでいるとき、境界のあるすべての測線を、精度向上用のデータとして保存する"""
        if not self.chk_save.get():
            return
        self._store()
        cur, saved = self.cur, 0
        for i, L in enumerate(self.lines):
            if L["bounds"]:
                self._load(i)
                saved += 1 if self.save_sample(auto=True) else 0
        self._load(cur)
        if saved:
            self.say(self.msg.cget("text") + f"\n(精度向上用のデータも {saved} 件保存しました)", True)

    # ---------- 精度向上のためのデータ (最適化)
    def open_tune(self):
        samples, skipped = load_samples(self.train_dir)
        if not samples:
            self.say("最適化に使える保存データがありません。境界を設定して、保存してください"
                     + ("\n(スケール未設定のデータは使えません)" if skipped["scale"] else ""), False)
            return
        ctk, app = self.ctk, self.app
        top = ctk.CTkToplevel(app)
        top.title("検出設定の最適化")
        top.geometry("660x600")
        top.transient(app)
        nb = sum(len(s_["truth"]) for s_ in samples)
        ctk.CTkLabel(top, text=f"保存データ {len(samples)} 件 / 人が確定した境界 {nb} 本",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=16, pady=(14, 2))
        notes = []
        if skipped["scale"]:
            notes.append(f"スケール未設定のため除外: {skipped['scale']} 件")
        if skipped["broken"] or skipped["empty"]:
            notes.append(f"読み込めない・境界なしのため除外: {skipped['broken'] + skipped['empty']} 件")
        if len(samples) < 3:
            notes.append("※データが少ないと、そのデータにだけ合った偏った設定になります。いろいろな画像を保存すると安定します")
        if notes:
            ctk.CTkLabel(top, text="\n".join(notes), justify="left", wraplength=620, text_color="#ffb74d",
                         font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        ctk.CTkLabel(top, justify="left", wraplength=620, font=ctk.CTkFont(size=12), text_color="gray70",
                     text="保存した境界を、検出の設定 (感度・平滑化・最小の年輪幅・境界の位置) の組み合わせごとに再現してみて、"
                          "一番よく一致する設定を探します。一致の判定は、年輪幅の25%以内です。").pack(anchor="w", padx=16, pady=(6, 4))
        bar = ctk.CTkProgressBar(top)
        bar.set(0)
        bar.pack(fill="x", padx=16, pady=4)
        box = ctk.CTkTextbox(top, height=300, font=ctk.CTkFont(family="Consolas", size=12))
        box.pack(fill="both", expand=True, padx=16, pady=6)
        box.configure(state="disabled")
        state = {"best": None, "cancel": False, "busy": False}
        cur = self.params()
        current = dict(smooth=cur["smooth"], min_ring=cur["min_ring"], sens=cur["sens"], mode=cur["mode"])
        MODE_JP = {"outer": "外側の端", "min": "最小位置", "inner": "内側の端"}

        def desc(p, r):
            return (f"  感度 {p['sens']:g}% / 平滑化 {p['smooth']:g} mm / 最小の年輪幅 {p['min_ring']:g} mm / 境界 = {MODE_JP[p['mode']]}\n"
                    f"  一致 {r['tp']} 本 / 余分 {r['fp']} 本 / 見逃し {r['fn']} 本   "
                    f"F1 {r['f1']:.3f}   位置の誤差 平均 {r['err'] * 1000:.0f} μm\n")

        def show(text):
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", text)
            box.configure(state="disabled")

        def done(res):
            state["busy"] = False
            btn_go.configure(state="normal")
            best, br, base = res
            if best is None:
                show("最適化を中止しました")
                return
            state["best"] = best
            txt = "【いまの設定】\n" + desc(current, base) + "\n【最適な設定】\n" + desc(best, br) + "\n"
            if br["f1"] > base["f1"] + 1e-9:
                txt += f"→ 適用すると、F1 が {base['f1']:.3f} から {br['f1']:.3f} に上がります。"
            else:
                txt += "→ いまの設定が、すでに最適に近いです。"
            if len(samples) < 3:
                txt += "\n(データが少ないため、参考値です)"
            show(txt)
            btn_apply.configure(state="normal" if best != current else "disabled")

        def go():
            if state["busy"]:
                return
            state["busy"], state["cancel"] = True, False
            btn_go.configure(state="disabled")
            btn_apply.configure(state="disabled")
            show("計算中…")

            def work():
                try:
                    res = tune(samples, current, progress=lambda f: app.after(0, bar.set, f),
                               cancel=lambda: state["cancel"])
                except Exception:  # noqa: BLE001
                    self.m.log_update_error("ring_tool.tune", traceback.format_exc())
                    res = (None, None, None)
                app.after(0, done, res)

            threading.Thread(target=work, daemon=True).start()

        def apply_best():
            b = state["best"]
            if not b:
                return
            for e, v in ((self.e_sens, b["sens"]), (self.e_smooth, b["smooth"]), (self.e_minring, b["min_ring"])):
                e.delete(0, "end")
                e.insert(0, f"{v:g}")
            self.w_bmode.set(BOUND_MODES[{"outer": 0, "min": 1, "inner": 2}[b["mode"]]])
            self.schedule()
            self.say("最適な検出設定を適用しました", True)
            state["cancel"] = True
            top.destroy()

        def close():
            state["cancel"] = True
            top.destroy()

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(4, 14))
        btn_go = ctk.CTkButton(btns, text="最適化を始める", width=140, command=go)
        btn_go.pack(side="left")
        btn_apply = ctk.CTkButton(btns, text="この設定を適用", width=140, state="disabled", fg_color="#2e8b57",
                                  hover_color="#256f46", command=apply_best)
        btn_apply.pack(side="left", padx=8)
        ctk.CTkButton(btns, text="閉じる", width=100, fg_color="gray40", hover_color="gray30",
                      command=close).pack(side="right")
        self.tune_dialog = dict(top=top, go=go, apply=apply_best, box=box, state=state)
        top.after(150, lambda: (top.lift(), top.focus_force()))


def install(app, m):
    if not hasattr(app, "add_page"):
        raise RuntimeError("update_020_graph_tool.py (右上のタブ機能) が必要です。先に updates フォルダへ入れてください")
    page = m.ctk.CTkFrame(app, fg_color="transparent")
    tool = RingTool(app, page, m)
    app.ring_tool = tool
    app.add_page(PAGE_RING, page, tool.on_show)


def apply(m):
    global M
    M = m
    m.HOOKS["init"].append(lambda app: install(app, m))
