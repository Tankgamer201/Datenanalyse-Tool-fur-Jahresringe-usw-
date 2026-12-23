"""グラフ作成ツール (更新ファイル)

dft_app.py と同じ場所の updates フォルダに入れて、アプリを起動し直すと、
画面の右上に「📊 解析 / 📈 グラフ作成ツール」の切り替えタブが追加されます。

できること:
  - 表示するデータの選択: 振幅 / パワー / dB / 位相 / 実部 / 虚部 / 元データ / 逆変換 / 元データ+逆変換
  - 散布図 / 折れ線 / 散布図+折れ線 / 棒グラフ の切り替え
  - 横軸を「k」「周波数」「周期」から選択。サンプリング間隔と時間の単位(秒・分・時間・日・週・月・年 など)を設定
  - 周期の表示単位の換算 (例: 1日ごとのデータを「週」「月」単位の周期で表示)
  - 対数軸、軸の範囲、色、線の太さ、点の大きさ、文字サイズ、テーマ、凡例の位置、タイトル、軸ラベル
  - 振幅の実信号換算 (×2/N)、上位ピークの強調とラベル表示
  - ズーム・移動 (ツールバー)
  - PNG 出力 (画像サイズ・解像度・透明背景を指定可能)
"""
import datetime
import traceback
import unicodedata
from pathlib import Path
from tkinter import filedialog, messagebox

import matplotlib
import numpy as np
from matplotlib.figure import Figure

DESCRIPTION = "画面右上のタブにグラフ作成ツールを追加 (周期の単位設定・散布図/折れ線の切替・PNG出力)"
MIN_API = 1

PAGE_MAIN = "📊 解析"
PAGE_TOOL = "📈 グラフ作成ツール"
M = None  # apply() で dft_app 本体のモジュールが入る

SPEC_DATA = ["振幅 |X|", "パワー |X|²", "パワー [dB]", "位相 [度]", "実部 Re X", "虚部 Im X"]
TIME_DATA = ["元データ x[n]", "逆変換 x'[n]", "元データ + 逆変換"]
DATA_EN = {
    "振幅 |X|": "Amplitude |X|", "パワー |X|²": "Power |X|²", "パワー [dB]": "Power [dB]",
    "位相 [度]": "Phase [deg]", "実部 Re X": "Re X", "虚部 Im X": "Im X",
    "元データ x[n]": "Original x[n]", "逆変換 x'[n]": "Inverse x'[n]",
    "元データ + 逆変換": "Original + Inverse",
}
STYLES = ["散布図", "折れ線", "散布図+折れ線", "棒グラフ"]
XMODES = ["k (番号)", "周波数", "周期"]
UNIT_SEC = {  # 1単位が何秒か (月・年は平均値)。「サンプル」は物理単位なし
    "サンプル": 1.0, "μs": 1e-6, "ms": 1e-3, "秒": 1.0, "分": 60.0, "時間": 3600.0,
    "日": 86400.0, "週": 604800.0, "月": 2629800.0, "年": 31557600.0,
}
COLORS = {
    "青": "#2f80ed", "オレンジ": "#f2994a", "緑": "#27ae60", "赤": "#eb5757", "紫": "#9b51e0",
    "水色": "#00b8d4", "ピンク": "#e84393", "グレー": "#888888", "黒/白 (自動)": None,
}
THEMES = ["アプリに合わせる", "白背景", "ダーク"]
LEGEND_POS = ["自動", "右上", "左上", "右下", "左下", "グラフ外(下)", "なし"]
LEGEND_LOC = {"自動": "best", "右上": "upper right", "左上": "upper left",
              "右下": "lower right", "左下": "lower left"}
EXPORT_SIZES = {
    "画面と同じ": None, "1280×720 (16:9)": (12.8, 7.2), "1600×900 (16:9)": (16.0, 9.0),
    "1920×1080 (16:9)": (19.2, 10.8), "1000×1000 (正方形)": (10.0, 10.0), "800×600 (4:3)": (8.0, 6.0),
}
EXPORT_SCALES = {"標準 (×1)": 1, "高解像度 (×2)": 2, "印刷用 (×3)": 3}


def _T(jp, en):
    """日本語フォントが無い環境では英語表記にする (本体の設定に従う)"""
    return M.T(jp, en) if M is not None else jp


def num(text):
    """数値の入力欄を読む (全角数字もOK)。空欄や不正な値は None。"""
    t = unicodedata.normalize("NFKC", str(text)).strip().replace(",", "")
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return None


# ================================================================ データ作成 (GUIに依存しない部分)
def resolve_units(c):
    u_in = (c["unit_in"] or "サンプル").strip()
    u_out = (c["unit_out"] or u_in).strip()
    f_in, f_out = UNIT_SEC.get(u_in), UNIT_SEC.get(u_out)
    # サンプル(単位なし)や自作の単位名のときは換算しない
    if u_in == "サンプル" or f_in is None or u_out == "サンプル" or f_out is None:
        u_out, f_in, f_out = u_in, 1.0, 1.0
    return u_in, u_out, f_in, f_out


def time_scale(N, c):
    """(表示単位での間隔 dt_out, 全体の長さ T_total, 表示単位名)"""
    _, u_out, f_in, f_out = resolve_units(c)
    dt = c["dt"] if (c["dt"] is not None and c["dt"] > 0) else 1.0
    dt_out = dt * f_in / f_out
    return dt_out, N * dt_out, u_out


def build(app, c):
    X = app.X
    if X is None:
        return {"msg": _T("データがありません。左側の「貼り付けて計算」を実行してください",
                          "No data. Paste data and calculate first.")}
    N = len(X)
    dt_out, T_tot, u = time_scale(N, c)
    data, xmode = c["data"], c["xmode"]
    name = _T(data, DATA_EN.get(data, data))

    if data in SPEC_DATA:
        k = np.arange(N)
        sel = (k <= N // 2) if c["onesided"] else np.ones(N, dtype=bool)
        if xmode == "周期":
            sel &= k > 0  # k=0 (平均) は周期が無限大
        kk = k[sel]
        if xmode == "周波数":
            xs = kk / T_tot
            xlabel = _T(f"周波数 [1/{u}]", f"Frequency [1/{u}]")
        elif xmode == "周期":
            xs = T_tot / kk
            xlabel = _T(f"周期 [{u}]", f"Period [{u}]")
        else:
            xs = kk.astype(float)
            xlabel = "k"

        mag = np.abs(X)
        scale = np.ones(N)
        if c["norm"]:  # 実信号の振幅に換算 (片側表示なら 0<k<N/2 は 2倍)
            scale = np.full(N, 1.0 / N)
            if c["onesided"]:
                dbl = (k > 0) & ~((N % 2 == 0) & (k == N // 2))
                scale[dbl] = 2.0 / N
        am = mag * scale
        if data == "振幅 |X|":
            y = am
            ylabel = _T("振幅 (実信号換算)", "Amplitude (real-signal)") if c["norm"] else "|X[k]|"
        elif data == "パワー |X|²":
            y, ylabel = am ** 2, "|X[k]|²"
        elif data == "パワー [dB]":
            y, ylabel = 20 * np.log10(np.maximum(am, 1e-300)), "[dB]"
        elif data == "位相 [度]":
            y = np.degrees(np.angle(X))
            y[mag < max(float(mag.max()), 1e-300) * 1e-9] = np.nan  # 微小成分の位相は意味がないので非表示
            ylabel = _T("位相 [度]", "Phase [deg]")
        elif data == "実部 Re X":
            y, ylabel = X.real * scale, "Re X[k]"
        else:
            y, ylabel = X.imag * scale, "Im X[k]"
        ys = y[sel]

        nonneg = data in ("振幅 |X|", "パワー |X|²")
        logy_active = bool(c["logy"] and nonneg)
        keep = np.ones(len(xs), dtype=bool)
        if c["logx"]:
            keep &= xs > 0
        if logy_active:
            keep &= ys > 0

        peaks = None
        if c["peaks"] and app.rank_rows:
            px, py, pl = [], [], []
            for row in app.rank_rows:
                kp = row[1]
                if kp >= N or not sel[kp]:
                    continue
                i = int(np.searchsorted(kk, kp))
                if i < len(kk) and kk[i] == kp and keep[i] and np.isfinite(ys[i]):
                    px.append(xs[i]); py.append(ys[i])
                    pl.append(f"{xs[i]:.4g}")
            if px:
                peaks = (np.array(px), np.array(py), pl)

        sub = _T("、片側", ", one-sided") if c["onesided"] else ""
        return dict(series=[dict(x=xs[keep], y=ys[keep], label=name, role="main")],
                    xlabel=xlabel, ylabel=ylabel, title=f"{name}  (N = {N}{sub})",
                    peaks=peaks, nonneg=nonneg, logy_active=logy_active, N=N)

    # ---- 時間軸のデータ
    n = np.arange(N)
    if xmode == "k (番号)":
        xs, xlabel = n.astype(float), "n"
    else:
        xs, xlabel = n * dt_out, _T(f"時間 [{u}]", f"Time [{u}]")
    series = []
    orig = np.asarray(app.x).real
    if data != "逆変換 x'[n]":
        series.append(dict(x=xs, y=orig, label=_T("元データ (実部)", "Original (Re)"),
                           role="main" if data == "元データ x[n]" else "base"))
    if data != "元データ x[n]":
        if app.xr is None:
            return {"msg": _T("逆変換の結果がありません。サイドバーの「逆変換 (IDFT) を行う」をオンにしてください",
                              "No inverse result. Turn on the inverse option in the sidebar.")}
        series.append(dict(x=xs, y=np.asarray(app.xr).real, label=_T("逆変換 (実部)", "Inverse (Re)"),
                           role="main"))
    return dict(series=series, xlabel=xlabel, ylabel="x[n]", title=f"{name}  (N = {N})",
                peaks=None, nonneg=False, logy_active=False, N=N)


# ================================================================ 描画
def theme(c):
    mode = c["theme"]
    if mode == "アプリに合わせる":
        dark = M.ctk.get_appearance_mode() == "Dark" if M is not None else True
        light_fig = "#ebebeb"
    else:
        dark = mode == "ダーク"
        light_fig = "#ffffff"
    if dark:
        return dict(dark=True, fig="#2b2b2b", ax="#1f1f1f", fg="#e6e6e6", grid="#888888", spine="#777777",
                    base="#a0a0a0", peak="#ff9f43")
    return dict(dark=False, fig=light_fig, ax="#ffffff", fg="#222222", grid="#999999", spine="#777777",
                base="#9a9a9a", peak="#d35400")


def draw_series(ax, xs, ys, style, color, lw, ms, label, base):
    order = np.argsort(xs, kind="stable")
    xs, ys = xs[order], ys[order]
    if style == "折れ線":
        ax.plot(xs, ys, color=color, lw=lw, label=label, zorder=3)
    elif style == "散布図+折れ線":
        ax.plot(xs, ys, color=color, lw=lw, marker="o", ms=ms, mec="none", label=label, zorder=3)
    elif style == "棒グラフ":
        ax.vlines(xs, base, ys, color=color, lw=max(0.6, lw * 0.7), alpha=0.6, zorder=2)
        ax.plot(xs, ys, color=color, ls="none", marker="o", ms=ms, mec="none", label=label, zorder=3)
    else:  # 散布図
        ax.plot(xs, ys, color=color, ls="none", marker="o", ms=ms, mec="none", label=label, zorder=3)


def render(fig, c, app):
    """fig にグラフを描く (画面表示と PNG 出力の両方で使う)。"""
    fig.clear()
    th = theme(c)
    fig.set_facecolor(th["fig"])
    d = build(app, c)
    fs = c["fs"]
    rc = {"font.size": fs, "axes.titlesize": fs + 2, "axes.labelsize": fs,
          "xtick.labelsize": fs - 1, "ytick.labelsize": fs - 1, "legend.fontsize": fs - 1}
    with matplotlib.rc_context(rc):
        ax = fig.add_subplot(111)
        ax.set_facecolor(th["ax"])
        for sp in ax.spines.values():
            sp.set_color(th["spine"])
        ax.tick_params(colors=th["fg"])
        if "msg" in d:
            ax.text(0.5, 0.5, d["msg"], transform=ax.transAxes, ha="center", va="center",
                    color=th["fg"], wrap=True)
            ax.set_axis_off()
            return

        color = COLORS.get(c["color"]) or th["fg"]
        logy = d["logy_active"]
        allpos = np.concatenate([s["y"][np.isfinite(s["y"])] for s in d["series"]]) if d["series"] else np.array([])
        base = 0.0
        if logy:
            pos = allpos[allpos > 0]
            base = float(pos.min()) * 0.5 if pos.size else 1e-12
        for s in d["series"]:
            col = color if s["role"] == "main" else th["base"]
            draw_series(ax, s["x"], s["y"], c["style"], col, c["lw"], c["ms"], s["label"], base)

        if d["peaks"] is not None:
            px, py, pl = d["peaks"]
            ax.plot(px, py, ls="none", marker="o", ms=c["ms"] + 5, color=th["peak"], mec=th["fg"],
                    mew=0.8, zorder=5, label=_T("上位ピーク", "Top peaks"))
            for j, i in enumerate(np.argsort(px)):  # 左から順に、高さを互い違いにして重なりを減らす
                ax.annotate(pl[i], (px[i], py[i]), textcoords="offset points",
                            xytext=(0, 9 + 13 * (j % 3)), ha="center",
                            fontsize=max(7, fs - 2), color=th["peak"], zorder=6,
                            arrowprops=dict(arrowstyle="-", color=th["peak"], lw=0.7, alpha=0.8,
                                            shrinkA=0, shrinkB=4))

        if c["logx"]:
            ax.set_xscale("log")
        if logy:
            ax.set_yscale("log")
        elif d["nonneg"] and allpos.size:
            ax.set_ylim(0, float(allpos.max()) * 1.15 if allpos.max() > 0 else 1)
        else:
            ax.margins(y=0.08)
        ax.margins(x=0.03)

        # 軸の範囲 (空欄は自動)
        xmin, xmax, ymin, ymax = c["xmin"], c["xmax"], c["ymin"], c["ymax"]
        if c["logx"]:
            xmin = xmin if (xmin is not None and xmin > 0) else None
        if logy:
            ymin = ymin if (ymin is not None and ymin > 0) else None
        if (xmin is not None or xmax is not None) and not (xmin is not None and xmax is not None and xmin >= xmax):
            xs_all = np.concatenate([s["x"] for s in d["series"]])
            xs_all = xs_all[np.isfinite(xs_all)]
            if xs_all.size and not c["logx"]:
                lo = xmin if xmin is not None else float(xs_all.min())
                hi = xmax if xmax is not None else float(xs_all.max())
                pad = 0.03 * (hi - lo) if hi > lo else 0.5
                ax.set_xlim(lo if xmin is not None else lo - pad, hi if xmax is not None else hi + pad)
            else:
                ax.set_xlim(left=xmin, right=xmax)
        if (ymin is not None or ymax is not None) and not (ymin is not None and ymax is not None and ymin >= ymax):
            ax.set_ylim(bottom=ymin, top=ymax)

        ax.set_title(c["title"] or d["title"], color=th["fg"])
        ax.set_xlabel(c["xlabel"] or d["xlabel"], color=th["fg"])
        ax.set_ylabel(c["ylabel"] or d["ylabel"], color=th["fg"])
        if c["grid"]:
            ax.grid(True, color=th["grid"], alpha=0.35, linewidth=0.7)

        handles, _ = ax.get_legend_handles_labels()
        if handles and c["legend"] != "なし":
            kw = dict(facecolor=th["ax"], edgecolor=th["spine"], labelcolor=th["fg"], framealpha=0.92)
            if c["legend"] == "グラフ外(下)":
                ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=min(4, len(handles)), **kw)
            else:
                ax.legend(loc=LEGEND_LOC.get(c["legend"], "best"), **kw)
        try:
            fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass


# ================================================================ タブ (GUI)
class GraphTool:
    def __init__(self, app, tab, m):
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

        self.app, self.m, self.ctk = app, m, m.ctk
        self._job = None
        self._xid = None
        self.sig = None
        ctk = self.ctk

        tab.grid_columnconfigure(1, weight=1)
        tab.grid_rowconfigure(0, weight=1)
        self.panel = ctk.CTkScrollableFrame(tab, width=285, label_text="設定")
        self.panel.grid(row=0, column=0, sticky="nsw", padx=(0, 8))
        right = ctk.CTkFrame(tab, corner_radius=10)
        right.grid(row=0, column=1, sticky="nsew")

        self.fig = Figure(figsize=(8, 5), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self.toolbar = NavigationToolbar2Tk(self.canvas, right, pack_toolbar=False)
        self.toolbar.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=4, pady=4)

        self._build_controls()

    # ---------- 部品づくり
    def _section(self, text):
        self.ctk.CTkLabel(self.panel, text=text, font=self.ctk.CTkFont(weight="bold"),
                          text_color=self.m.ACCENT).pack(anchor="w", padx=6, pady=(14, 2))

    def _caption(self, text):
        self.ctk.CTkLabel(self.panel, text=text, font=self.ctk.CTkFont(size=12),
                          text_color="gray70").pack(anchor="w", padx=6)

    def _option(self, label, values, default):
        self._caption(label)
        w = self.ctk.CTkOptionMenu(self.panel, values=values, command=self.schedule)
        w.set(default)
        w.pack(fill="x", padx=6, pady=(0, 4))
        return w

    def _combo(self, label, values, default):
        self._caption(label)
        w = self.ctk.CTkComboBox(self.panel, values=values, command=self.schedule)
        w.set(default)
        w.pack(fill="x", padx=6, pady=(0, 4))
        w.bind("<Return>", self.schedule)
        w.bind("<FocusOut>", self.schedule)
        return w

    def _entry(self, label, default="", placeholder=""):
        self._caption(label)
        w = self.ctk.CTkEntry(self.panel, placeholder_text=placeholder)
        if default:
            w.insert(0, default)
        w.pack(fill="x", padx=6, pady=(0, 4))
        w.bind("<Return>", self.schedule)
        w.bind("<FocusOut>", self.schedule)
        return w

    def _check(self, text, default):
        w = self.ctk.CTkCheckBox(self.panel, text=text, command=self.schedule)
        (w.select if default else w.deselect)()
        w.pack(anchor="w", padx=6, pady=3)
        return w

    def _slider(self, name, lo, hi, default, steps, fmt="{:.1f}"):
        lbl = self.ctk.CTkLabel(self.panel, text=f"{name}: {fmt.format(default)}",
                                font=self.ctk.CTkFont(size=12), text_color="gray70")
        lbl.pack(anchor="w", padx=6)

        def cb(v):
            lbl.configure(text=f"{name}: {fmt.format(v)}")
            self.schedule()

        s = self.ctk.CTkSlider(self.panel, from_=lo, to=hi, number_of_steps=steps, command=cb)
        s.set(default)
        s.pack(fill="x", padx=6, pady=(0, 6))
        s._label, s._name, s._fmt = lbl, name, fmt
        return s

    def _set_slider(self, s, v):
        s.set(v)
        s._label.configure(text=f"{s._name}: {s._fmt.format(v)}")

    def _build_controls(self):
        ctk = self.ctk
        self._section("① 表示するデータ")
        self.w_data = self._option("データの種類", SPEC_DATA + TIME_DATA, SPEC_DATA[0])
        self.w_style = self._option("グラフの種類", STYLES, "散布図")

        self._section("② 横軸と単位")
        self.w_xmode = self._option("横軸", XMODES, "k (番号)")
        self.e_dt = self._entry("サンプリング間隔 (元データ1行ぶんの時間)", "1")
        self.w_unit_in = self._combo("その時間の単位", list(UNIT_SEC), "サンプル")
        self.w_unit_out = self._combo("周期・周波数を表示する単位", list(UNIT_SEC), "サンプル")
        self.info = ctk.CTkLabel(self.panel, text="", justify="left", font=ctk.CTkFont(size=11),
                                 text_color="gray60", wraplength=250)
        self.info.pack(anchor="w", padx=6, pady=(2, 4))

        self._section("③ 表示オプション")
        self.w_onesided = self._check("片側のみ (k ≤ N/2)", True)
        self.w_norm = self._check("振幅を実信号の大きさに換算 (×2/N)", False)
        self.w_peaks = self._check("上位ピークを強調してラベル表示", True)
        self.w_logx = self._check("横軸を対数", False)
        self.w_logy = self._check("縦軸を対数 (振幅・パワーのみ)", False)
        self.w_grid = self._check("グリッド", True)
        self.w_legend = self._option("凡例", LEGEND_POS, "自動")

        self._section("④ 軸の範囲 (空欄は自動)")
        self.e_xmin = self._entry("横軸 最小")
        self.e_xmax = self._entry("横軸 最大")
        self.e_ymin = self._entry("縦軸 最小")
        self.e_ymax = self._entry("縦軸 最大")

        self._section("⑤ 見た目")
        self.w_color = self._option("色", list(COLORS), "青")
        self.s_lw = self._slider("線の太さ", 0.5, 5.0, 1.5, 45)
        self.s_ms = self._slider("点の大きさ", 1.0, 12.0, 4.0, 22)
        self.s_fs = self._slider("文字サイズ", 8, 20, 11, 12, "{:.0f}")
        self.w_theme = self._option("背景テーマ", THEMES, THEMES[0])
        self.e_title = self._entry("タイトル", placeholder="空欄で自動")
        self.e_xlabel = self._entry("横軸ラベル", placeholder="空欄で自動")
        self.e_ylabel = self._entry("縦軸ラベル", placeholder="空欄で自動")

        self._section("⑥ PNG 出力")
        self.w_size = self._option("画像サイズ", list(EXPORT_SIZES), "1280×720 (16:9)")
        self.w_scale = self._option("解像度", list(EXPORT_SCALES), "高解像度 (×2)")
        self.w_transp = self._check("背景を透明にする", False)
        ctk.CTkButton(self.panel, text="💾  PNG で保存", height=40, font=ctk.CTkFont(size=14, weight="bold"),
                      command=self.export_png).pack(fill="x", padx=6, pady=(8, 4))
        ctk.CTkButton(self.panel, text="🔄  グラフを更新", height=30, fg_color="gray35", hover_color="gray25",
                      command=self.refresh).pack(fill="x", padx=6, pady=(0, 4))
        self.msg = ctk.CTkLabel(self.panel, text="", wraplength=250, justify="left",
                                font=ctk.CTkFont(size=12), text_color="gray70")
        self.msg.pack(anchor="w", padx=6, pady=(2, 10))

    # ---------- 設定の取得・反映
    def cfg(self):
        return dict(
            data=self.w_data.get(), style=self.w_style.get(), xmode=self.w_xmode.get(),
            dt=num(self.e_dt.get()), unit_in=self.w_unit_in.get(), unit_out=self.w_unit_out.get(),
            onesided=bool(self.w_onesided.get()), norm=bool(self.w_norm.get()),
            peaks=bool(self.w_peaks.get()), logx=bool(self.w_logx.get()), logy=bool(self.w_logy.get()),
            grid=bool(self.w_grid.get()), legend=self.w_legend.get(),
            xmin=num(self.e_xmin.get()), xmax=num(self.e_xmax.get()),
            ymin=num(self.e_ymin.get()), ymax=num(self.e_ymax.get()),
            color=self.w_color.get(), lw=float(self.s_lw.get()), ms=float(self.s_ms.get()),
            fs=int(round(self.s_fs.get())), theme=self.w_theme.get(),
            title=self.e_title.get().strip(), xlabel=self.e_xlabel.get().strip(),
            ylabel=self.e_ylabel.get().strip(), transparent=bool(self.w_transp.get()),
        )

    def current_series(self):
        """いま表示しているグラフのデータ (CSV出力用)。build() の結果をそのまま返す。"""
        return build(self.app, self.cfg())

    def schedule(self, *_):
        """設定の変更が続いても描き直しは1回にまとめる"""
        if self._job is not None:
            try:
                self.app.after_cancel(self._job)
            except Exception:  # noqa: BLE001
                pass
        self._job = self.app.after(150, self.refresh)

    def _on_new_data(self):
        """新しいデータが来たとき、点の大きさなどを自動で見やすく調整する"""
        app = self.app
        N = len(app.X)
        self._set_slider(self.s_ms, 5.0 if N <= 300 else 3.0 if N <= 2000 else 2.0)
        (self.w_onesided.select if app.fold_used else self.w_onesided.deselect)()

    def refresh(self, *_):
        self._job = None
        app = self.app
        if app.X is not None and id(app.X) != self._xid:
            self._xid = id(app.X)
            self._on_new_data()
        c = self.cfg()
        self.sig = (id(app.X), id(app.xr), tuple(sorted(app.selected)), app.inv_mode.get())
        self._update_info(c)
        try:
            render(self.fig, c, app)
        except Exception:  # noqa: BLE001
            self.m.log_update_error("graph_tool.render", traceback.format_exc())
            self.msg.configure(text="グラフの描画でエラーが出ました (updates/update_errors.log)", text_color=self.m.NG)
        self.canvas.draw_idle()
        try:
            self.toolbar.update()
        except Exception:  # noqa: BLE001
            pass

    def _update_info(self, c):
        X = self.app.X
        if X is None:
            self.info.configure(text="")
            return
        N = len(X)
        dt_out, T, u = time_scale(N, c)
        self.info.configure(
            text=f"N = {N} / 全体の長さ = {T:.6g} {u}\n"
                 f"周波数の刻み = {1 / T:.6g} /{u}\n"
                 f"測れる最短の周期 = {2 * dt_out:.6g} {u}")

    # ---------- PNG 出力
    def export_png(self):
        app = self.app
        if app.X is None:
            messagebox.showinfo("PNG 出力", "データがありません。先に「貼り付けて計算」を実行してください。")
            return
        c = self.cfg()
        size = EXPORT_SIZES.get(self.w_size.get())
        scale = EXPORT_SCALES.get(self.w_scale.get(), 1)
        w_in, h_in = size if size else tuple(self.fig.get_size_inches())
        dpi = 100 * scale
        home = Path.home()
        init_dir = next((p for p in (home / "Pictures", home / "Desktop", home) if p.exists()), home)
        path = filedialog.asksaveasfilename(
            title="PNG で保存", defaultextension=".png", filetypes=[("PNG 画像", "*.png")],
            initialdir=str(init_dir), initialfile=f"dft_graph_{datetime.datetime.now():%Y%m%d_%H%M%S}.png")
        if not path:
            return
        try:
            fig = Figure(figsize=(w_in, h_in), dpi=dpi)
            render(fig, c, app)
            fig.savefig(path, dpi=dpi, facecolor=fig.get_facecolor(), transparent=c["transparent"])
            self.msg.configure(
                text=f"保存しました ({int(w_in * dpi)}×{int(h_in * dpi)} px)\n{path}", text_color=self.m.OK)
        except Exception as e:  # noqa: BLE001
            self.m.log_update_error("graph_tool.export", traceback.format_exc())
            self.msg.configure(text=f"保存に失敗しました: {e}", text_color=self.m.NG)


def _find_tabview(widget, ctk):
    for ch in widget.winfo_children():
        if isinstance(ch, ctk.CTkTabview):
            return ch
        found = _find_tabview(ch, ctk)
        if found is not None:
            return found
    return None


def install(app, m):
    """画面の右上に「📊 解析 / 📈 グラフ作成ツール」の切り替えタブを置く。
    他の更新ファイルが app.add_page(名前, 画面, 表示時の処理) でタブを足せるようにもする。"""
    ctk = m.ctk
    tabs = _find_tabview(app, ctk)
    if tabs is None:
        raise RuntimeError("本体の画面が見つかりません (本体のバージョンが違う可能性があります)")
    main = tabs.master  # 本体の解析画面 (グラフ + ランキング表)

    # 左のサイドバーは上下2行ぶんに広げ、右側の最上段にタブ用の帯を作る
    for w in app.grid_slaves():
        if int(w.grid_info().get("column", -1)) == 0:
            w.grid(row=0, column=0, rowspan=2, sticky="nsew")
            break
    app.grid_rowconfigure(0, weight=0)
    app.grid_rowconfigure(1, weight=1)

    header = ctk.CTkFrame(app, fg_color="transparent")
    header.grid(row=0, column=1, sticky="ew", padx=16, pady=(12, 0))
    main.grid(row=1, column=1, sticky="nsew", padx=16, pady=(8, 16))
    main.grid_rowconfigure(0, weight=5)  # 上段のグラフ
    main.grid_rowconfigure(1, weight=2)  # 下段のランキング表 (10行は最低限の高さで確保される)
    try:  # 上段グラフの「最低でもこの高さ」を小さくして、下段の表に高さを回す
        app.canvas.get_tk_widget().configure(width=480, height=230)
    except Exception:  # noqa: BLE001
        pass

    page = ctk.CTkFrame(app, fg_color="transparent")
    page.grid(row=1, column=1, sticky="nsew", padx=16, pady=(8, 16))
    page.grid_remove()
    tool = GraphTool(app, page, m)
    app.graph_tool = tool

    pages = {PAGE_MAIN: main, PAGE_TOOL: page}
    on_show = {PAGE_TOOL: tool.refresh}
    app.pages, app.page_on_show = pages, on_show

    def switch(name):
        for n, w in pages.items():
            if n == name:
                w.grid()
            else:
                w.grid_remove()
        cb = on_show.get(name)
        if cb:
            try:
                cb()
            except Exception:  # noqa: BLE001
                m.log_update_error(f"page:{name}", traceback.format_exc())

    seg = ctk.CTkSegmentedButton(header, values=list(pages), command=switch, height=36,
                                 font=ctk.CTkFont(size=14, weight="bold"))
    seg.set(PAGE_MAIN)
    seg.pack(side="right")
    app.top_tabs = seg

    def go(name):  # プログラムからの切り替え用
        seg.set(name)
        switch(name)

    def add_page(name, widget, show_cb=None):
        """右上のタブに新しい画面を追加する (他の更新ファイル用)。widget は app の直下に作った枠。"""
        widget.grid(row=1, column=1, sticky="nsew", padx=16, pady=(8, 16))
        widget.grid_remove()
        pages[name] = widget
        if show_cb:
            on_show[name] = show_cb
        cur = seg.get()
        seg.configure(values=list(pages))
        seg.set(cur)

    app.switch_top_tab = go
    app.add_page = add_page

    def watch():
        try:
            if seg.get() == PAGE_TOOL:
                sig = (id(app.X), id(app.xr), tuple(sorted(app.selected)), app.inv_mode.get())
                if sig != tool.sig:  # 再計算・逆変換・選択の変更に自動で追従
                    tool.refresh()
        except Exception:  # noqa: BLE001
            m.log_update_error("graph_tool.watch", traceback.format_exc())
        try:
            app.after(300, watch)
        except Exception:  # noqa: BLE001
            pass

    app.after(300, watch)


def apply(m):
    global M
    M = m
    m.HOOKS["init"].append(lambda app: install(app, m))
