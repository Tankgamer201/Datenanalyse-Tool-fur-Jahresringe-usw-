"""谷の幅ツール (更新ファイル)

事前に update_020_graph_tool.py (右上のタブ機能) が updates フォルダに入っている必要があります。
入れて起動し直すと、右上のタブに「🔎 谷の幅ツール」が追加されます。

やること:
  1. Excel でデータ (x と y の列) をコピーして「貼り付けて解析」を押す
     (x列・y列は何列目でも指定できます。見出し行があっても構いません)
  2. y が「しきい値」以下になっている連続区間 (=谷) を見つける
  3. 各谷の最小位置を、微分 (傾き) が 0 になる点として、ほぼ 0 ぴったりまで求める
       - 傾きが 負 → 正 に変わる場所を見つける
       - その周りのデータに多項式を当てはめ、その微分が 0 になる位置を機械精度まで求める
       - 求めた位置での傾き (≒0) を表に表示する
  4. 各谷の幅などを、好きな項目・好きな列位置で出力する
       - 行をそろえて出力 (最小位置に一番近い行にだけ値を入れる。元データの右隣などに貼れる)
       - 谷ごとの一覧 (1谷=1行)

幅の定義 (どちらかを選べます):
  A. しきい値以下の区間の幅 : y がしきい値と交わる左右の位置の間隔 (交点は直線補間で求める)
  B. 微分の最急点どうしの間隔 : 最小位置の左で最も急に下がる点と、右で最も急に上がる点の間隔
"""
import traceback
import unicodedata

import matplotlib
import numpy as np
from matplotlib.figure import Figure

DESCRIPTION = "谷の幅ツール (微分で傾き0まで精密化する方式 / しきい値以下の連続区間の最小値の点を使う方式)"
MIN_API = 1

PAGE_VALLEY = "🔎 谷の幅ツール"
M = None  # apply() で dft_app 本体のモジュールが入る

WIDTH_MODES = ["A: しきい値以下の区間の幅", "B: 微分の最急点どうしの間隔"]
WIDTH_MODES_SIMPLE = ["A: しきい値以下の区間の幅 (交点は直線補間)", "C: 区間の端のデータ点どうしの幅",
                      "D: 最小値としきい値の中間の高さでの幅"]  # 微分を使わない方式の、幅の定義
PAGE_VALLEY_MIN = "📉 谷の幅(最小値)"
SMOOTH_CHOICES = ["なし", "3点", "5点", "7点", "9点", "11点"]
FIT_CHOICES = ["±3点", "±4点", "±6点", "±8点", "±12点", "±16点"]
METHOD_CHOICES = ["スプライン (データ点を通る・高精度)", "多項式 (ノイズに強い)"]
FILL_CHOICES = ["谷の間を直線でつなぐ (空白なしの連続した値)", "谷の区間すべて (しきい値以下の行)", "最小位置の1行のみ",
                "次の谷の手前まで続ける (階段状)"]
OTHER_CHOICES = ["空欄", "0"]
COL_CHOICES = [str(i) for i in range(1, 13)]
BLANK_CHOICES = [str(i) for i in range(0, 7)]
OUT_COLS = [("width", "谷の幅"), ("x0", "最小位置x"), ("y0", "最小値y"),
            ("xs", "区間の開始x"), ("xe", "区間の終了x"), ("slope", "最小位置の傾き")]
OUT_LABEL = dict(OUT_COLS)


def _T(jp, en):
    return M.T(jp, en) if M is not None else jp


# ================================================================ データ解析 (GUIに依存しない部分)
def to_float(text):
    t = unicodedata.normalize("NFKC", str(text)).strip().replace(",", "")
    if not t:
        return float("nan")
    try:
        return float(t)
    except ValueError:
        return float("nan")


def parse_table(raw, xcol=1, ycol=2):
    """Excel からコピーした文字列を読む。x列・y列は何列目でも指定できる (1始まり)。
    1列だけ貼ったときは、行番号を x とし、その列を y とする。
    先頭行が数値でなければ見出し行として扱う。行の位置 (並び) は崩さない。"""
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise ValueError("データがありません")
    cells = [ln.split("\t") for ln in lines]
    ncols = max(len(c) for c in cells)
    one_col = ncols < 2
    if not one_col and (xcol > ncols or ycol > ncols):
        raise ValueError(f"貼り付けたデータは {ncols} 列です (x列={xcol}, y列={ycol} は範囲外)")

    def row_vals(c):
        if one_col:
            return None, to_float(c[0])
        xv = to_float(c[xcol - 1]) if len(c) >= xcol else float("nan")
        yv = to_float(c[ycol - 1]) if len(c) >= ycol else float("nan")
        return xv, yv

    x0, y0 = row_vals(cells[0])
    header = not (np.isfinite(y0) and (one_col or np.isfinite(x0)))
    start = 1 if header else 0
    body = cells[start:]
    if len(body) < 3:
        raise ValueError("データが少なすぎます (3行以上必要です)")
    X = np.full(len(body), np.nan)
    Y = np.full(len(body), np.nan)
    for i, c in enumerate(body):
        xv, yv = row_vals(c)
        X[i] = (i + 1.0) if one_col else xv
        Y[i] = yv
    pad = lambda c: list(c) + [""] * (ncols - len(c))  # noqa: E731
    return dict(X=X, Y=Y, header=header, n=len(body), one_col=one_col, ncols=ncols, xcol=xcol, ycol=ycol,
                cells=[pad(c) for c in body], header_cells=pad(cells[0]) if header else None)


def smooth_nan(Y, w):
    """欠損値を無視した移動平均 (谷の検出用)"""
    n = len(Y)
    w = min(w, n if n % 2 == 1 else n - 1)
    if w <= 1:
        return Y.copy()
    f = np.isfinite(Y)
    k = np.ones(w)
    num = np.convolve(np.where(f, Y, 0.0), k, mode="same")
    den = np.convolve(f.astype(float), k, mode="same")
    out = np.full_like(Y, np.nan)
    ok = f & (den > 0)
    out[ok] = num[ok] / den[ok]
    return out


def refine_extremum(xm, s, j):
    """傾き s の極値 (最小/最大) の位置を、3点の放物線で補間して求める"""
    if 0 < j < len(s) - 1 and np.isfinite(s[j - 1:j + 2]).all():
        px, py = xm[j - 1:j + 2], s[j - 1:j + 2]
        if len(np.unique(px)) == 3:
            try:
                a2, b2, _ = np.polyfit(px, py, 2)
                if a2 != 0:
                    xv = -b2 / (2 * a2)
                    if min(px) <= xv <= max(px):
                        return float(xv)
            except Exception:  # noqa: BLE001
                pass
    return float(xm[j])


def find_runs(mask):
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return []
    groups = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
    return [(int(g[0]), int(g[-1])) for g in groups]


def refine_min(X, Y, m, half, x_guess):
    """谷底の最小位置を、傾き (微分) が 0 になる点としてほぼ 0 ぴったりまで求める。
    最小点 m の周り ±half 点に多項式 (4次) を当てはめ、その導関数の根を求めてニュートン法で磨く。
    戻り値: (最小位置 x0, その位置の値 y0, その位置での傾き dy/dx) / 求められなければ None"""
    n = len(X)
    lo, hi = max(0, m - half), min(n - 1, m + half)
    while hi - lo + 1 < 7 and (lo > 0 or hi < n - 1):  # 点が足りなければ窓を広げる
        lo, hi = max(0, lo - 1), min(n - 1, hi + 1)
    if hi - lo + 1 < 5:
        return None
    xs, ys = X[lo:hi + 1], Y[lo:hi + 1]
    xc = float(xs.mean())
    sc = float(max(xs.max() - xs.min(), 1e-300) / 2.0)
    u = (xs - xc) / sc  # 計算を安定させるため [-1, 1] 付近に正規化
    deg = min(4, len(xs) - 2)
    try:
        c = np.polyfit(u, ys, deg)
    except Exception:  # noqa: BLE001
        return None
    dc, d2 = np.polyder(c), np.polyder(np.polyder(c))
    roots = np.roots(dc) if len(dc) > 1 else np.array([])
    ug = (x_guess - xc) / sc
    cand = [r.real for r in roots
            if abs(r.imag) <= 1e-9 * max(1.0, abs(r)) and u.min() <= r.real <= u.max()
            and np.polyval(d2, r.real) > 0]
    if not cand:
        return None
    r = min(cand, key=lambda t: abs(t - ug))
    for _ in range(8):  # ニュートン法で傾き 0 の位置を機械精度まで磨く
        f, fp = np.polyval(dc, r), np.polyval(d2, r)
        if fp == 0:
            break
        step = f / fp
        r -= step
        if abs(step) < 1e-16:
            break
    return float(xc + r * sc), float(np.polyval(c, r)), float(np.polyval(dc, r) / sc)


def cubic_spline_coef(x, y):
    """自然3次スプライン。各区間 i で y = a + b t + c t^2 + d t^3  (t = x - x[i])"""
    n = len(x)
    h = np.diff(x)
    A = np.zeros((n, n))
    r = np.zeros(n)
    A[0, 0] = A[-1, -1] = 1.0
    for i in range(1, n - 1):
        A[i, i - 1], A[i, i], A[i, i + 1] = h[i - 1], 2 * (h[i - 1] + h[i]), h[i]
        r[i] = 3 * ((y[i + 1] - y[i]) / h[i] - (y[i] - y[i - 1]) / h[i - 1])
    c = np.linalg.solve(A, r)
    b = (y[1:] - y[:-1]) / h - h * (2 * c[:-1] + c[1:]) / 3
    d = (c[1:] - c[:-1]) / (3 * h)
    return y[:-1], b, c[:-1], d, h


def refine_min_spline(X, Y, m, half, x_guess):
    """データ点を通る3次スプラインを作り、その導関数が 0 になる谷底の位置を求める。
    導関数は各区間で2次式なので、解の公式で解析的に (=機械精度で) 傾き 0 の位置が求まる。
    ノイズが少ないデータでは最も高精度。戻り値は refine_min と同じ (x0, y0, 傾き)。"""
    n = len(X)
    half = max(half, 5)
    lo, hi = max(0, m - half), min(n - 1, m + half)
    xs, ys = X[lo:hi + 1], Y[lo:hi + 1]
    o = np.argsort(xs)
    xs, ys = xs[o], ys[o]
    if len(xs) < 5 or np.any(np.diff(xs) <= 0):
        return None
    try:
        a, b, c, d, h = cubic_spline_coef(xs, ys)
    except Exception:  # noqa: BLE001
        return None
    best = None
    for i in range(len(h)):
        qa, qb, qc = 3 * d[i], 2 * c[i], b[i]
        if abs(qa) < 1e-300:
            roots = [-qc / qb] if qb != 0 else []
        else:
            disc = qb * qb - 4 * qa * qc
            if disc < 0:
                continue
            sq = np.sqrt(disc)
            roots = [(-qb + sq) / (2 * qa), (-qb - sq) / (2 * qa)]
        for t in roots:
            if 0 <= t <= h[i] and 2 * c[i] + 6 * d[i] * t > 0:  # 区間内で、下に凸 (=谷)
                xr = xs[i] + t
                if best is None or abs(xr - x_guess) < abs(best[0] - x_guess):
                    best = (float(xr), i, float(t))
    if best is None:
        return None
    xr, i, t = best
    return (xr, float(a[i] + b[i] * t + c[i] * t * t + d[i] * t ** 3),
            float(b[i] + 2 * c[i] * t + 3 * d[i] * t * t))


def analyze(X, Y, T, mode=0, smooth=1, fit_half=4, fit_method="spline", simple=False):
    """しきい値 T 以下の連続区間ごとに、最小位置と幅を求める。
    空欄や文字の行は読み飛ばして解析し、結果の行位置は元の行に戻す。
    戻り値: 谷の情報の辞書のリスト (データの並び順)"""
    idx = np.flatnonzero(np.isfinite(X) & np.isfinite(Y))
    if idx.size < 3:
        return []
    valleys = _analyze_core(X[idx], Y[idx], T, mode, smooth, fit_half, fit_method, simple)
    for v in valleys:
        v["row"] = int(idx[v["row"]])
        v["row_a"] = int(idx[v["a"]])  # 谷の区間 (しきい値以下の連続部分) の最初の行
        v["row_b"] = int(idx[v["b"]])  # 同じく最後の行
    return valleys


def _cross_level(X, Y, m, a, b, level, direction):
    """最小点 m から左 (direction=-1) か右 (+1) へ進んで、y が level を超える位置 (直線補間)。
    区間の外の隣の点まで見に行く。見つからなければ (区間の端の x, True=端で切れている)"""
    n = len(X)
    j = m
    while a <= j <= b:
        if Y[j] >= level:
            k = j - direction  # 1つ最小点側の点 (level より低い)
            return float(X[k] + (level - Y[k]) * (X[j] - X[k]) / (Y[j] - Y[k])), False
        j += direction
    k = (a - 1) if direction < 0 else (b + 1)  # 区間の外の隣の点 (しきい値より高い)
    edge_pt = a if direction < 0 else b
    if 0 <= k < n and Y[k] > level:
        return float(X[edge_pt] + (level - Y[edge_pt]) * (X[k] - X[edge_pt]) / (Y[k] - Y[edge_pt])), False
    return float(X[edge_pt]), True


def _analyze_core(X, Y, T, mode=0, smooth=1, fit_half=4, fit_method="spline", simple=False):
    """simple=False: 傾き (微分) が 0 になる点を最小位置とする / simple=True: 区間の中で一番小さい値の点を最小位置とする。
    mode (幅の定義): 0=A しきい値以下の区間の幅 / 1=B 微分の最急点どうしの間隔 (微分の方式のみ)
                     2=C 区間の端のデータ点どうしの幅 / 3=D 最小値としきい値の中間の高さでの幅"""
    n = len(X)
    runs = find_runs(Y <= T)
    Ys = smooth_nan(Y, smooth)
    with np.errstate(all="ignore"):
        dy = Ys[1:] - Ys[:-1]
        dx = np.abs(X[1:] - X[:-1])
        s = dy / dx  # 行の並びに沿った傾き (微分)
    s[~np.isfinite(s)] = np.nan
    xm = (X[1:] + X[:-1]) / 2.0  # 傾きの位置 (隣り合う2点の中間)

    valleys = []
    for no, (a, b) in enumerate(runs, start=1):
        notes = []
        slope = float("nan")
        if simple:
            # --- 最小位置: 連続してしきい値以下の区間の中で、一番小さい値の点
            seg = np.arange(a, b + 1)
            ymin = float(Y[seg].min())
            ties = seg[Y[seg] == ymin]
            m = int(ties[len(ties) // 2])  # 同じ最小値が並ぶときは、その中央の点
            x0, y0 = float(X[m]), ymin
            method = "最小値の点"
            if len(ties) > 1:
                notes.append(f"同じ最小値が {len(ties)} 点あり、中央の点を採用")
        else:
            # --- 谷底の検出: 傾きが 負 → 正(0以上) に変わる点
            ps = np.arange(max(a, 1), min(b, n - 2) + 1)
            cand = [int(p) for p in ps
                    if np.isfinite(s[p - 1]) and np.isfinite(s[p]) and s[p - 1] < 0 <= s[p]]
            if cand:
                m = cand[int(np.argmin(Ys[cand]))]
                den = s[m] - s[m - 1]
                x0 = float(xm[m - 1] + (-s[m - 1]) * (xm[m] - xm[m - 1]) / den)
                y0 = float(Y[m])
                method = "微分(補間)"
                # --- 傾きがほぼ 0 ぴったりになる位置まで精密化
                ref, how = None, ""
                if fit_method == "spline":
                    ref, how = refine_min_spline(X, Y, m, fit_half, x0), "スプライン"
                if ref is None:  # スプラインで求められない、または多項式を選んだ場合
                    ref, how = refine_min(X, Y, m, fit_half, x0), "多項式"
                if ref is not None:
                    x0, y0, slope = ref
                    method = f"傾き0まで精密化({how})"
                else:
                    notes.append("傾き0までの精密化ができず、補間値を使用")
            else:
                seg = np.arange(a, b + 1)
                m = int(seg[np.argmin(Y[seg])])
                x0, y0 = float(X[m]), float(Y[m])
                method = "最小点"
                notes.append("微分で谷を検出できず(端・点が少ない)、最小のデータ点を使用")
        # 出力する行 = 最小位置に一番近い行
        rows = np.arange(a, b + 1)
        row = int(rows[np.argmin(np.abs(X[rows] - x0))])

        # --- 幅A: しきい値と交わる左右の位置の間隔
        xl, xr, edge = float(X[a]), float(X[b]), False
        if a > 0 and Y[a - 1] > T:
            xl = float(X[a - 1] + (T - Y[a - 1]) * (X[a] - X[a - 1]) / (Y[a] - Y[a - 1]))
        else:
            edge = True
        if b < n - 1 and Y[b + 1] > T:
            xr = float(X[b] + (T - Y[b]) * (X[b + 1] - X[b]) / (Y[b + 1] - Y[b]))
        else:
            edge = True
        width_a = abs(xr - xl)
        if edge and mode in (0, 1):
            notes.append("区間がデータの端で切れている")

        width_b = width_c = width_d = float("nan")
        span = (min(xl, xr), max(xl, xr))
        if simple:
            # --- 幅C: 区間の最初と最後のデータ点どうし (補間しない)
            width_c = float(abs(X[b] - X[a]))
            # --- 幅D: 最小値としきい値の中間の高さ (半値幅のようなもの) での幅
            level = (y0 + T) / 2.0
            dl, el = _cross_level(X, Y, m, a, b, level, -1)
            dr, er = _cross_level(X, Y, m, a, b, level, +1)
            width_d = abs(dr - dl)
            if mode == 2:
                span = (float(min(X[a], X[b])), float(max(X[a], X[b])))
                if a == 0 or b == n - 1:
                    notes.append("区間がデータの端で切れている")
            elif mode == 3:
                span = (min(dl, dr), max(dl, dr))
                if el or er:
                    notes.append("中間の高さの位置が、データの端で見つからない")
        else:
            # --- 幅B: 最小位置の左で最も急に下がる点と、右で最も急に上がる点の間隔
            lo_s, hi_s = max(a - 1, 0), min(b, n - 2)
            sl, sr = s[lo_s:m], s[m:hi_s + 1]
            if sl.size and sr.size and np.isfinite(sl).any() and np.isfinite(sr).any():
                jl = lo_s + int(np.nanargmin(sl))
                jr = m + int(np.nanargmax(sr))
                if s[jl] < 0 < s[jr]:
                    width_b = float(abs(refine_extremum(xm, s, jr) - refine_extremum(xm, s, jl)))
            if mode == 1 and not np.isfinite(width_b):
                notes.append("急な傾きを両側で検出できず、幅を求められない")

        width = {0: width_a, 1: width_b, 2: width_c, 3: width_d}.get(mode, width_a)
        valleys.append(dict(no=no, a=a, b=b, m=m, row=row, x0=x0, y0=y0, slope=slope, method=method,
                            x_start=span[0], x_end=span[1],
                            width_a=float(width_a), width_b=width_b, width_c=width_c, width_d=width_d,
                            width=float(width), note=" / ".join(notes)))
    return valleys


def cell_value(v, key):
    return {"width": v["width"], "x0": v["x0"], "y0": v["y0"], "xs": v["x_start"],
            "xe": v["x_end"], "slope": v["slope"]}[key]


def fmt_val(val, key):
    if not np.isfinite(val):
        return ""
    return f"{val:.6g}" if key == "slope" else f"{val:.10g}"


def cell_text(v, key):
    return fmt_val(cell_value(v, key), key)


def fill_rows(valleys, i, n, fill):
    """i 番目の谷 (行の順に並べたもの) の値を入れる行の範囲"""
    v = valleys[i]
    if fill == "one":      # 最小位置に一番近い行だけ
        return range(v["row"], v["row"] + 1)
    if fill == "run":      # 谷の区間 (しきい値以下の行) すべて
        return range(v["row_a"], v["row_b"] + 1)
    end = valleys[i + 1]["row_a"] - 1 if i + 1 < len(valleys) else n - 1  # 次の谷の手前まで続ける
    return range(v["row_a"], end + 1)


def x_header(parsed):
    """位置 (左の列) の見出し。Excelに見出し (例: distance) があれば、その名前をそのまま使う"""
    hc = parsed.get("header_cells")
    if hc and not parsed["one_col"]:
        t = str(hc[parsed["xcol"] - 1]).strip()
        if t:
            return t
    return "番号" if parsed["one_col"] else "x"


def x_cell(parsed, i):
    """i 行目の位置 (左の列) の値。元のセルの文字のまま"""
    return str(i + 1) if parsed["one_col"] else str(parsed["cells"][i][parsed["xcol"] - 1])


def build_aligned(parsed, valleys, keys, blank=0, include_orig=False, fill="one", other="", left_x=False):
    """元データと同じ行数の出力。
    fill: "one"=最小位置の1行だけ / "run"=谷の区間の行すべて / "hold"=次の谷の手前まで同じ値を続ける
          "interp"=谷の間を x の位置に応じて直線でつなぎ、空白のない連続した値にする
    other: 値を入れない行に入れる文字 ("" か "0")
    blank: 元データの右隣から空ける列数 / include_orig: 元データも一緒に出す
    left_x: いちばん左に、位置 (distance など) の列を付ける (元データも出すときは、すでに入っているので付けない)"""
    use_x = left_x and not include_orig
    heads = [OUT_LABEL[k] for k in keys]
    n = parsed["n"]
    out = [[other] * len(keys) for _ in range(n)]
    ordered = sorted(valleys, key=lambda q: q["row_a"])
    if fill == "interp":
        # 各谷の最小位置 x0 に値を置き、その間を行の x に応じて直線補間する (両端は最も近い谷の値のまま)
        X = parsed["X"]
        rows = np.flatnonzero(np.isfinite(X))
        by_x = sorted(valleys, key=lambda q: q["x0"])
        for j, k in enumerate(keys):
            pts = [(q["x0"], cell_value(q, k)) for q in by_x if np.isfinite(cell_value(q, k))]
            if not pts or rows.size == 0:
                continue
            px = np.array([t[0] for t in pts])
            pv = np.array([t[1] for t in pts])
            for r, val in zip(rows, np.interp(X[rows], px, pv)):
                out[int(r)][j] = fmt_val(float(val), k)
    else:
        for i, v in enumerate(ordered):
            cells = [cell_text(v, k) for k in keys]
            for r in fill_rows(ordered, i, n, fill):
                out[r] = list(cells)
    pad = [""] * blank
    lines = []
    if parsed["header"]:
        base = parsed["header_cells"] if include_orig else ([x_header(parsed)] if use_x else [])
        lines.append("\t".join(list(base) + pad + heads))
    for i in range(parsed["n"]):
        base = parsed["cells"][i] if include_orig else ([x_cell(parsed, i)] if use_x else [])
        lines.append("\t".join(list(base) + pad + out[i]))
    return "\n".join(lines)


def build_list(parsed, valleys, keys, left_x=False):
    """谷ごとに1行の一覧 (番号 + 選んだ項目 + 行番号)。left_x: いちばん左に、谷の最小位置 (distance など) を付ける"""
    off = 2 if parsed["header"] else 1
    ks = [k for k in keys if not (left_x and k == "x0")]  # 左に付けるので、項目の「最小位置x」は重ねない
    head = ([x_header(parsed)] if left_x else []) + ["番号"] + [OUT_LABEL[k] for k in ks] + ["行番号"]
    rows = ["\t".join(head)]
    for v in valleys:
        rows.append("\t".join(([cell_text(v, "x0")] if left_x else []) + [str(v["no"])]
                              + [cell_text(v, k) for k in ks] + [str(v["row"] + off)]))
    return "\n".join(rows)


# ================================================================ 画面
class ValleyTool:
    def __init__(self, app, page, m, simple=False):
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
        from tkinter import ttk

        self.app, self.m, self.ctk = app, m, m.ctk
        self.simple = simple  # True: 微分を使わず、区間の中の一番小さい値の点を最小位置にする
        self.raw = None
        self.parsed = None
        self._pkey = None
        self.valleys = []
        self.T = float("nan")
        ctk = self.ctk

        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(0, weight=1)

        # ---- 左: 設定
        panel = ctk.CTkScrollableFrame(page, width=285, label_text="設定")
        panel.grid(row=0, column=0, sticky="nsw", padx=(0, 8))
        self.panel = panel
        self._label("使い方", bold=True)
        ctk.CTkLabel(
            panel, justify="left", wraplength=250, font=ctk.CTkFont(size=12), text_color="gray70",
            text=("Excelでx列とy列を含む範囲をコピー → 「貼り付けて解析」。\n"
                  "yがしきい値以下で連続している区間ごとに、その中で一番小さい値の点を最小位置とし、幅などを出力します。"
                  "(微分は使いません)") if simple else
                 ("Excelでx列とy列を含む範囲をコピー → 「貼り付けて解析」。\n"
                  "yがしきい値以下の連続区間ごとに、微分で最小位置を求め、幅などを出力します。"),
        ).pack(anchor="w", padx=6, pady=(0, 6))
        self.btn_paste = ctk.CTkButton(panel, text="📋  貼り付けて解析", height=42,
                                       font=ctk.CTkFont(size=14, weight="bold"), command=self.on_paste)
        self.btn_paste.pack(fill="x", padx=6, pady=(4, 8))

        self._label("入力の列 (貼り付けた範囲の何列目か)", bold=True)
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(0, 6))
        ctk.CTkLabel(row, text="x列", text_color="gray70").pack(side="left")
        self.w_xcol = ctk.CTkOptionMenu(row, values=COL_CHOICES, width=64, command=self.reanalyze)
        self.w_xcol.set("1")
        self.w_xcol.pack(side="left", padx=(4, 14))
        ctk.CTkLabel(row, text="y列", text_color="gray70").pack(side="left")
        self.w_ycol = ctk.CTkOptionMenu(row, values=COL_CHOICES, width=64, command=self.reanalyze)
        self.w_ycol.set("2")
        self.w_ycol.pack(side="left", padx=(4, 0))

        self._label("しきい値 (yがこの値以下)", bold=True)
        self.e_th = ctk.CTkEntry(panel, placeholder_text="例: 0.5")
        self.e_th.pack(fill="x", padx=6, pady=(0, 6))
        self.e_th.bind("<Return>", self.reanalyze)
        self.e_th.bind("<FocusOut>", self.reanalyze)

        self._label("幅の定義", bold=True)
        self.w_mode = ctk.CTkOptionMenu(panel, values=WIDTH_MODES_SIMPLE if simple else WIDTH_MODES,
                                        command=self.reanalyze)
        self.w_mode.pack(fill="x", padx=6, pady=(0, 6))
        self.w_meth = ctk.CTkOptionMenu(panel, values=METHOD_CHOICES, command=self.reanalyze)
        self.w_fit = ctk.CTkOptionMenu(panel, values=FIT_CHOICES, command=self.reanalyze)
        self.w_fit.set("±4点")
        self.w_smooth = ctk.CTkOptionMenu(panel, values=SMOOTH_CHOICES, command=self.reanalyze)
        if not simple:  # 微分の方式だけの設定
            self._label("傾き0の位置の求め方", bold=True)
            self.w_meth.pack(fill="x", padx=6, pady=(0, 6))
            self._label("当てはめ範囲 (谷底の前後の点数)", bold=True)
            self.w_fit.pack(fill="x", padx=6, pady=(0, 6))
            self._label("谷の検出の平滑化 (ノイズが多いとき)", bold=True)
            self.w_smooth.pack(fill="x", padx=6, pady=(0, 6))
        ctk.CTkButton(panel, text="🔄  再解析", height=30, fg_color="gray35", hover_color="gray25",
                      command=self.reanalyze).pack(fill="x", padx=6, pady=(2, 4))
        ctk.CTkButton(panel, text="🔍  グラフを全体表示に戻す", height=30, fg_color="gray35", hover_color="gray25",
                      command=lambda: self.draw()).pack(fill="x", padx=6, pady=(0, 10))

        self._label("出力する項目", bold=True)
        self.chk = {}
        for key, label in OUT_COLS:
            if simple and key == "slope":  # 傾きは、微分の方式だけ
                continue
            cb = ctk.CTkCheckBox(panel, text=label)
            if key == "width":
                cb.select()
            cb.pack(anchor="w", padx=6, pady=2)
            self.chk[key] = cb
        self.chk_leftx = ctk.CTkCheckBox(panel, text="左に位置の列 (distanceなど) を付ける")
        self.chk_leftx.select()
        self.chk_leftx.pack(anchor="w", padx=6, pady=(8, 2))
        self._label("値の入れ方 (連続させる範囲)", bold=True)
        self.w_fill = ctk.CTkOptionMenu(panel, values=FILL_CHOICES)
        self.w_fill.pack(fill="x", padx=6, pady=(0, 4))
        self._label("谷以外の行に入れる値", bold=True)
        self.w_other = ctk.CTkOptionMenu(panel, values=OTHER_CHOICES)
        self.w_other.pack(fill="x", padx=6, pady=(0, 4))
        self._label("データの右隣から空ける列数", bold=True)
        self.w_blank = ctk.CTkOptionMenu(panel, values=BLANK_CHOICES)
        self.w_blank.set("0")
        self.w_blank.pack(fill="x", padx=6, pady=(0, 4))
        self.chk_orig = ctk.CTkCheckBox(panel, text="元データも一緒にコピー (1列目から貼る)")
        self.chk_orig.pack(anchor="w", padx=6, pady=(4, 6))
        self.btn_col = ctk.CTkButton(panel, text="📤  行をそろえてコピー", height=42, state="disabled",
                                     fg_color="#2e8b57", hover_color="#256f46",
                                     font=ctk.CTkFont(size=14, weight="bold"), command=self.copy_aligned)
        self.btn_col.pack(fill="x", padx=6, pady=(2, 4))
        self.btn_list = ctk.CTkButton(panel, text="📤  谷ごとの一覧をコピー (1谷=1行)", height=32,
                                      state="disabled", command=self.copy_list)
        self.btn_list.pack(fill="x", padx=6, pady=(0, 6))
        ctk.CTkLabel(panel, justify="left", wraplength=250, font=ctk.CTkFont(size=11), text_color="gray60",
                     text="「行をそろえて」は、元データと同じ行数で出力します。値を入れる範囲は「値の入れ方」で選べます。"
                          "貼り付ける列は、空ける列数で調整できます。"
                     ).pack(anchor="w", padx=6, pady=(0, 6))

        self.info = ctk.CTkLabel(panel, text="", justify="left", wraplength=250,
                                 font=ctk.CTkFont(size=12), text_color="gray70")
        self.info.pack(anchor="w", padx=6, pady=(4, 2))
        self.msg = ctk.CTkLabel(panel, text="", justify="left", wraplength=250, font=ctk.CTkFont(size=12))
        self.msg.pack(anchor="w", padx=6, pady=(2, 10))

        # ---- 右: グラフ + 結果表
        right = ctk.CTkFrame(page, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=3)
        right.grid_rowconfigure(1, weight=2)

        plot_box = ctk.CTkFrame(right, corner_radius=10)
        plot_box.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        self.fig = Figure(figsize=(8, 4), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_box)
        self.toolbar = NavigationToolbar2Tk(self.canvas, plot_box, pack_toolbar=False)
        self.toolbar.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=4, pady=4)

        table_box = ctk.CTkFrame(right, corner_radius=10)
        table_box.grid(row=1, column=0, sticky="nsew")
        table_box.grid_columnconfigure(0, weight=1)
        table_box.grid_rowconfigure(0, weight=1)
        cols = ["no", "x0", "y0", "slope", "width", "span", "row", "note"]
        heads = ["番号", "最小位置 x", "最小値 y", "傾き (当てはめ曲線)", "幅", "区間 (開始〜終了)", "行", "備考"]
        widths = [42, 100, 85, 155, 80, 165, 40, 150]
        if simple:  # 最小値の方式には、傾きの列は要らない
            for lst in (cols, heads, widths):
                del lst[3]
        self.tree = ttk.Treeview(table_box, columns=cols, show="headings", style="Rank.Treeview",
                                 selectmode="browse")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="center" if c != "note" else "w")
        sb = ttk.Scrollbar(table_box, orient="vertical", command=self.tree.yview)
        sbx = ttk.Scrollbar(table_box, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=(6, 0))
        sb.grid(row=0, column=1, sticky="ns", pady=(6, 0), padx=(0, 4))
        sbx.grid(row=1, column=0, sticky="ew", padx=(6, 0), pady=(0, 4))
        self.tree.bind("<<TreeviewSelect>>", self.on_row_select)

        self.draw()

    def _label(self, text, bold=False):
        self.ctk.CTkLabel(self.panel, text=text, font=self.ctk.CTkFont(weight="bold" if bold else "normal"),
                          text_color=self.m.ACCENT if bold else "gray70").pack(anchor="w", padx=6, pady=(8, 2))

    # ---------- 動作
    def say(self, text, ok=None):
        color = self.m.OK if ok is True else self.m.NG if ok is False else "gray70"
        self.msg.configure(text=text, text_color=color)

    def on_show(self):
        self.draw()

    def keys(self):
        return [k for k, _ in OUT_COLS if k in self.chk and self.chk[k].get()]

    def on_paste(self):
        try:
            raw = self.app.clipboard_get()
        except Exception:  # noqa: BLE001
            self.say("クリップボードが空です", False)
            return
        self.load_text(raw)

    def load_text(self, raw):
        """タブ区切りの文字列を読み込んで解析する (貼り付け・CSVの読み込みの共通部分)"""
        self.raw, self._pkey, self.parsed = raw, None, None
        if not self._parse():
            return
        P = self.parsed
        if not self.e_th.get().strip():
            self.say("しきい値を入力してください (yの範囲は上に表示しています)", False)
            self.valleys = []
            self.fill_table()
            self.draw()
            return
        self.reanalyze()

    def _parse(self):
        """貼り付けた文字列を (x列, y列 の指定に従って) 読み直す。変更が無ければ使い回す。"""
        key = (int(self.w_xcol.get()), int(self.w_ycol.get()))
        if self.parsed is not None and key == self._pkey:
            return True
        try:
            self.parsed = parse_table(self.raw, *key)
        except ValueError as e:
            self.parsed = None
            self.say(str(e), False)
            return False
        self._pkey = key
        P = self.parsed
        fin = np.isfinite(P["X"]) & np.isfinite(P["Y"])
        if fin.sum() < 3:
            self.parsed = None
            self.say("数値として読み取れる行が少なすぎます (x列・y列の指定を確認してください)", False)
            return False
        kind = "1列 (x は行番号)" if P["one_col"] else f"{P['ncols']} 列 (x={key[0]}列 / y={key[1]}列)"
        self.info.configure(
            text=f"{kind}  {P['n']} 行{'・見出しあり' if P['header'] else ''}\n"
                 f"x: {np.nanmin(P['X']):.6g} 〜 {np.nanmax(P['X']):.6g}\n"
                 f"y: {np.nanmin(P['Y']):.6g} 〜 {np.nanmax(P['Y']):.6g}")
        return True

    def reanalyze(self, *_):
        if self.raw is None or not self._parse():
            return
        P = self.parsed
        T = to_float(self.e_th.get())
        if not np.isfinite(T):
            self.say("しきい値を数値で入力してください", False)
            return
        mode = {"A": 0, "B": 1, "C": 2, "D": 3}.get(self.w_mode.get()[:1], 0)
        sm = self.w_smooth.get()
        w = 1 if sm == "なし" else int(sm.replace("点", ""))
        half = int(self.w_fit.get().replace("±", "").replace("点", ""))
        try:
            meth = "spline" if self.w_meth.get().startswith("スプライン") else "poly"
            self.valleys = analyze(P["X"], P["Y"], T, mode, 1 if self.simple else w, half, meth, self.simple)
        except Exception:  # noqa: BLE001
            self.m.log_update_error("valley_tool.analyze", traceback.format_exc())
            self.say("解析でエラーが出ました (updates/update_errors.log)", False)
            return
        self.T = T
        self.fill_table()
        self.draw()
        has = bool(self.valleys)
        for b in (self.btn_col, self.btn_list):
            b.configure(state="normal" if has else "disabled")
        cnt = int(np.sum(np.isfinite(P["Y"]) & (P["Y"] <= T)))
        if has:
            ng = sum(1 for v in self.valleys if not np.isfinite(v["width"]))
            extra = f" (幅を求められない谷 {ng} 個)" if ng else ""
            sl = [abs(v["slope"]) for v in self.valleys if np.isfinite(v["slope"])]
            extra2 = f"\n最小位置での傾きの最大 {max(sl):.2e}" if sl else ""
            self.say(f"谷を {len(self.valleys)} 個検出 (しきい値以下の点 {cnt} 点){extra}{extra2}"
                     + ("\n最小位置 = 各区間で一番小さい値の点" if self.simple else ""), True)
        else:
            self.say(f"しきい値 {T:g} 以下のデータがありません (yの最小は {np.nanmin(P['Y']):.6g})", False)

    def fill_table(self):
        self.tree.delete(*self.tree.get_children())
        if self.parsed is None:
            return
        off = 2 if self.parsed["header"] else 1
        for v in self.valleys:
            w = f"{v['width']:.6g}" if np.isfinite(v["width"]) else "-"
            sl = f"{v['slope']:.2e}" if np.isfinite(v["slope"]) else "-"
            vals = [v["no"], f"{v['x0']:.8g}", f"{v['y0']:.6g}", sl, w,
                    f"{v['x_start']:.6g} 〜 {v['x_end']:.6g}", v["row"] + off, v["note"]]
            if self.simple:
                del vals[3]
            self.tree.insert("", "end", iid=f"v{v['no']}", values=vals)

    def on_row_select(self, _event=None):
        sel = self.tree.selection()
        if not sel or self.parsed is None:
            return
        v = next((q for q in self.valleys if f"v{q['no']}" == sel[0]), None)
        if v is not None:
            self.draw(focus=v)

    # ---------- グラフ
    def draw(self, focus=None):
        dark = self.ctk.get_appearance_mode() == "Dark"
        fg = "#e6e6e6" if dark else "#222222"
        self.fig.clear()
        self.fig.set_facecolor("#2b2b2b" if dark else "#ebebeb")
        ax = self.fig.add_subplot(111)
        ax.set_facecolor("#1f1f1f" if dark else "#ffffff")
        for sp in ax.spines.values():
            sp.set_color("#777777")
        ax.tick_params(colors=fg)
        ax.grid(True, color="#888888", alpha=0.3, linewidth=0.7)
        P = self.parsed
        if P is None:
            ax.set_title(_T("「貼り付けて解析」を押すとここに表示されます", "Paste data and analyze"), color=fg)
            self.canvas.draw_idle()
            return
        X, Y = P["X"], P["Y"]
        fin = np.isfinite(X) & np.isfinite(Y)
        ax.plot(X[fin], Y[fin], color="#4da3ff" if dark else "#2f80ed", lw=1.2,
                marker="o" if fin.sum() <= 400 else None, ms=3, mec="none", label=_T("データ", "Data"))
        orange = "#ff9f43" if dark else "#d35400"
        if self.valleys:
            ax.axhline(self.T, color=orange, ls="--", lw=1.0,
                       label=_T(f"しきい値 {self.T:g}", f"Threshold {self.T:g}"))
            for i, v in enumerate(self.valleys):
                is_focus = focus is not None and v["no"] == focus["no"]
                ax.axvspan(v["x_start"], v["x_end"], color=orange, alpha=0.35 if is_focus else 0.14, lw=0)
                ax.plot([v["x0"]], [v["y0"]], marker="v", color="#eb5757", ms=9 if is_focus else 6,
                        mec=fg, mew=0.6, ls="none", zorder=5,
                        label=(_T("最小値の点", "Minimum point") if self.simple
                               else _T("最小位置 (傾き0)", "Minimum (slope 0)")) if i == 0 else None)
                if len(self.valleys) <= 30 and np.isfinite(v["width"]):
                    ax.annotate(f"{v['width']:.4g}", (v["x0"], v["y0"]), textcoords="offset points",
                                xytext=(0, -16), ha="center", fontsize=9, color=fg, zorder=6)
            if focus is not None:
                pad = max(focus["x_end"] - focus["x_start"], 1e-12) * 1.5
                ax.set_xlim(focus["x_start"] - pad, focus["x_end"] + pad)
        ax.set_xlabel("x", color=fg)
        ax.set_ylabel("y", color=fg)
        ax.set_title(_T("データと検出した谷 (行をクリックで拡大)", "Data and detected valleys"), color=fg)
        ax.legend(facecolor="#333333" if dark else "#ffffff", edgecolor="#777777", labelcolor=fg,
                  framealpha=0.9, loc="best", fontsize=9)
        try:
            self.fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass
        self.canvas.draw_idle()
        try:
            self.toolbar.update()
        except Exception:  # noqa: BLE001
            pass

    # ---------- コピー
    def _clip(self, text):
        self.app.clipboard_clear()
        self.app.clipboard_append(text)
        self.app.update()

    def _ready(self):
        if self.parsed is None or not self.valleys:
            return None
        keys = self.keys()
        if not keys:
            self.say("出力する項目を1つ以上選んでください", False)
            return None
        return keys

    def aligned_text(self):
        """「行をそろえてコピー」と同じ内容のテキスト (タブ区切り)。出せないときは None"""
        keys = self._ready()
        if keys is None:
            return None
        fv = self.w_fill.get()
        fill = ("interp" if fv.startswith("谷の間") else "run" if fv.startswith("谷の区間")
                else "hold" if fv.startswith("次の谷") else "one")
        other = "0" if self.w_other.get() == "0" else ""
        return build_aligned(self.parsed, self.valleys, keys, int(self.w_blank.get()),
                             bool(self.chk_orig.get()), fill, other, bool(self.chk_leftx.get()))

    def list_text(self):
        """「谷ごとの一覧」と同じ内容のテキスト (タブ区切り)。出せないときは None"""
        keys = self._ready()
        return None if keys is None else build_list(self.parsed, self.valleys, keys, bool(self.chk_leftx.get()))

    def copy_aligned(self):
        keys = self._ready()
        if keys is None:
            return
        blank = int(self.w_blank.get())
        orig = bool(self.chk_orig.get())
        fv = self.w_fill.get()
        fill = ("interp" if fv.startswith("谷の間") else "run" if fv.startswith("谷の区間")
                else "hold" if fv.startswith("次の谷") else "one")
        other = "0" if self.w_other.get() == "0" else ""
        self._clip(build_aligned(self.parsed, self.valleys, keys, blank, orig, fill, other,
                                 bool(self.chk_leftx.get())))
        n = self.parsed["n"] + (1 if self.parsed["header"] else 0)
        where = "元データの1列目から" if orig else (f"元データの右隣から{blank}列空けて" if blank else "元データの右隣に")
        self.say(f"コピーしました ({n} 行 × 項目 {len(keys)} 個)。{where}貼り付けてください", True)

    def copy_list(self):
        keys = self._ready()
        if keys is None:
            return
        self._clip(build_list(self.parsed, self.valleys, keys, bool(self.chk_leftx.get())))
        self.say(f"谷ごとの一覧をコピーしました ({len(self.valleys)} 件)", True)


def install(app, m):
    if not hasattr(app, "add_page"):
        raise RuntimeError("update_020_graph_tool.py (右上のタブ機能) が必要です。先に updates フォルダへ入れてください")
    page = m.ctk.CTkFrame(app, fg_color="transparent")
    tool = ValleyTool(app, page, m)
    app.valley_tool = tool
    app.add_page(PAGE_VALLEY, page, tool.on_show)
    # 微分を使わない、最小値の点の方式のタブ (同じ画面のしくみを使い回す)
    page2 = m.ctk.CTkFrame(app, fg_color="transparent")
    tool2 = ValleyTool(app, page2, m, simple=True)
    app.valley_tool_min = tool2
    app.add_page(PAGE_VALLEY_MIN, page2, tool2.on_show)


def apply(m):
    global M
    M = m
    m.HOOKS["init"].append(lambda app: install(app, m))
