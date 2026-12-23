"""CSV入力・CSV出力 (更新ファイル)

updates フォルダに入れて、アプリを起動し直すと、次の画面にCSVのボタンが追加されます。

  解析画面 (左のサイドバー)   : [📂 CSV読込] [💾 CSV保存] [⚙]
      読込 : CSVの列を選んで、貼り付けと同じように計算する
      保存 : 計算結果 (k・入力・X の実部/虚部・絶対値・位相、逆変換) をCSVに保存
  谷の幅ツール               : CSVを開く / 行をそろえてCSV保存 / 谷ごとの一覧をCSV保存
  グラフ作成ツール            : 表示しているグラフのデータをCSV保存

CSV の書式は環境で違うため、[⚙] の「CSV設定」で選べます (設定は updates/csv_settings.json に保存)。
  読込 (初期値は自動判定)  : 区切り文字 (カンマ / セミコロン / タブ)、小数点 (ピリオド / カンマ)、文字コード
  保存 (初期値)            : カンマ区切り・ピリオドの小数点・UTF-8 BOM付き (Excelでそのまま開ける形式)
  ※ドイツ語版Excelなどは、保存を「セミコロン + カンマの小数点」にすると、ダブルクリックで正しく開けます。

読み込み時は、桁区切り (1,234.5 / 1.234,5) も数値として扱います。
"""
import csv
import datetime
import json
import re
import threading
import traceback
import unicodedata
from pathlib import Path
from tkinter import filedialog

import numpy as np

DESCRIPTION = "CSVの読み込み・保存 (解析画面・谷の幅ツール・グラフ作成ツール)"
MIN_API = 1
M = None  # apply() で dft_app 本体のモジュールが入る

IN_DELIMS = {"自動判定": None, "カンマ (,)": ",", "セミコロン (;)": ";", "タブ": "\t"}
OUT_DELIMS = {"カンマ (,)": ",", "セミコロン (;)": ";", "タブ": "\t"}
IN_DEC = ["自動判定", "ピリオド (1.5)", "カンマ (1,5)"]
OUT_DEC = ["ピリオド (1.5)", "カンマ (1,5)"]
IN_ENC = ["自動判定", "UTF-8", "Shift_JIS (Windows日本語)"]
OUT_ENC = ["UTF-8 (BOM付き・Excel向け)", "UTF-8", "Shift_JIS (Windows日本語)"]
CODEC = {"UTF-8": "utf-8", "Shift_JIS (Windows日本語)": "cp932", "UTF-8 (BOM付き・Excel向け)": "utf-8-sig"}
DEFAULT_CFG = dict(in_delim="自動判定", in_dec="自動判定", in_enc="自動判定",
                   out_delim="カンマ (,)", out_dec="ピリオド (1.5)", out_enc="UTF-8 (BOM付き・Excel向け)")
CFG = dict(DEFAULT_CFG)

NUM_RE = re.compile(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")
DEC_COMMA_RE = re.compile(r"[-+]?[\d.]*\d,\d+([eE][-+]?\d+)?")


def _settings_path():
    return Path(getattr(M, "UPDATE_DIR", Path("."))) / "csv_settings.json"


def load_settings():
    try:
        data = json.loads(_settings_path().read_text(encoding="utf-8"))
        for k in DEFAULT_CFG:
            if k in data:
                CFG[k] = data[k]
    except Exception:  # noqa: BLE001
        pass


def save_settings():
    try:
        _settings_path().write_text(json.dumps(CFG, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


# ================================================================ 読み込み (GUIに依存しない部分)
def decode_bytes(b, enc_choice):
    if b.startswith(b"\xef\xbb\xbf"):
        return b[3:].decode("utf-8", errors="replace"), "UTF-8"
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16", errors="replace"), "UTF-16"
    if enc_choice == "UTF-8":
        return b.decode("utf-8", errors="replace"), "UTF-8"
    if enc_choice.startswith("Shift_JIS"):
        return b.decode("cp932", errors="replace"), "Shift_JIS"
    try:
        return b.decode("utf-8"), "UTF-8"
    except UnicodeDecodeError:
        pass
    try:
        return b.decode("cp932"), "Shift_JIS"
    except UnicodeDecodeError:
        return b.decode("latin-1"), "Latin-1"


def detect_delim(lines):
    """区切り文字を判定する。1列だけで小数点がカンマのファイル (例: 0,0987) は区切り無し (None) とする。"""
    lines = [ln for ln in lines if ln.strip()][:30]
    if not lines:
        return ","
    body = lines[1:] if len(lines) > 1 else lines
    if body and all(re.fullmatch(r"\s*[-+]?[\d.]*\d,\d+([eE][-+]?\d+)?\s*", ln) for ln in body) \
            and all(ln.count(";") == 0 and ln.count("\t") == 0 for ln in lines):
        return None
    best, best_score = None, 0
    for d in ("\t", ";", ","):  # 同点なら、この順に優先
        counts = [ln.count(d) for ln in lines]
        nz = [c for c in counts if c > 0]
        if not nz:
            continue
        mode = max(set(nz), key=nz.count)
        score = sum(1 for c in counts if c == mode)
        if score > best_score:
            best, best_score = d, score
    return best or ","


def norm_num(cell, dec):
    """桁区切りと小数点を、ピリオドの小数点に直す (数値に見えるセルだけ)"""
    t = cell.strip()
    if not t:
        return t
    n = unicodedata.normalize("NFKC", t)  # 全角の数字 (１２３．５) は半角にそろえる (数値に見えるセルだけ)
    if n != t and (NUM_RE.fullmatch(n.replace(",", "")) or DEC_COMMA_RE.fullmatch(n)):
        t = n
    if dec == ",":
        if re.fullmatch(r"[-+]?[\d.]*\d,\d+([eE][-+]?\d+)?", t):
            return t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", t):
        return t.replace(",", "")
    return t


def parse_csv_text(text, cfg):
    """CSV の文字列 → (行のリスト, 判定結果の説明)。数値は小数点がピリオドの形に直す。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise ValueError("CSVにデータがありません")
    delim = IN_DELIMS.get(cfg["in_delim"])
    if delim is None and cfg["in_delim"] == "自動判定":
        delim = detect_delim(lines)
        auto_d = True
    else:
        auto_d = False
    if delim is None:  # 1列だけのデータ
        rows = [[ln.strip()] for ln in lines]
    else:
        rows = [r for r in csv.reader(lines, delimiter=delim)]
    dc = cfg["in_dec"]
    if dc.startswith("カンマ"):
        dec = ","
    elif dc.startswith("ピリオド"):
        dec = "."
    else:  # 自動: 区切りがカンマ以外で、カンマの小数に見えるセルがあれば、カンマの小数点とみなす
        dec = "."
        if delim != ",":
            if any(DEC_COMMA_RE.fullmatch(c.strip()) for r in rows[:200] for c in r):
                dec = ","
    rows = [[norm_num(c, dec) for c in r] for r in rows]
    dname = {None: "なし(1列)", ",": "カンマ", ";": "セミコロン", "\t": "タブ"}[delim]
    info = f"区切り={dname}{'(自動)' if auto_d else ''} / 小数点={'カンマ' if dec == ',' else 'ピリオド'}"
    return rows, info


def read_csv(path):
    b = Path(path).read_bytes()
    text, enc = decode_bytes(b, CFG["in_enc"])
    rows, info = parse_csv_text(text, CFG)
    return rows, f"{info} / 文字コード={enc}"


def is_numberish(c):
    t = c.strip().replace(" ", "")
    if not t:
        return True
    if NUM_RE.fullmatch(t):
        return True
    try:  # 複素数 (1+2i / 1+2j)
        complex(t.replace("i", "j").replace("I", "j").replace("J", "j"))
        return True
    except ValueError:
        return False


def has_header(rows):
    return bool(rows) and not all(is_numberish(c) for c in rows[0])


def rows_to_text(rows):
    return "\n".join("\t".join(r) for r in rows)


# ================================================================ 書き出し
def fmt_out(v, dec):
    if isinstance(v, (float, np.floating)):
        s = f"{float(v):.15g}" if np.isfinite(v) else ""
    else:
        s = "" if v is None else str(v)
    if dec == "," and NUM_RE.fullmatch(s):
        s = s.replace(".", ",")
    return s


def write_csv(path, rows):
    delim = OUT_DELIMS[CFG["out_delim"]]
    dec = "," if CFG["out_dec"].startswith("カンマ") else "."
    with open(path, "w", newline="", encoding=CODEC[CFG["out_enc"]], errors="replace") as f:
        w = csv.writer(f, delimiter=delim, lineterminator="\r\n")
        for r in rows:
            w.writerow([fmt_out(c, dec) for c in r])


def tab_text_to_rows(text):
    return [ln.split("\t") for ln in text.split("\n")]


def result_rows(app):
    """解析画面の結果を、CSVの行にする"""
    X, x, xr = app.X, app.x, app.xr
    N = len(X)
    head = ["k", "入力(実部)", "入力(虚部)", "X実部", "X虚部", "絶対値", "位相(度)"]
    if xr is not None:
        head += ["逆変換(実部)", "逆変換(虚部)"]
    rows = [head]
    ph = np.degrees(np.angle(X))
    for k in range(N):
        r = [k, x[k].real, x[k].imag, X[k].real, X[k].imag, abs(X[k]), ph[k]]
        if xr is not None:
            r += [xr[k].real, xr[k].imag]
        rows.append(r)
    return rows


def ranking_rows(app):
    rows = [["順位", "k", "周期(サンプル)", "振幅", "位相(度)", "エネルギー寄与(%)", "使用(1=はい)"]]
    for r, k, period, amp, ph, share in app.rank_rows:
        rows.append([r, k, period, amp, ph, share, 1 if k in app.selected else 0])
    return rows


def series_rows(d):
    """グラフ作成ツールのデータ (build() の結果) を、CSVの行にする"""
    series = d["series"]
    x0 = np.asarray(series[0]["x"])
    if all(len(s["x"]) == len(x0) and np.array_equal(s["x"], x0) for s in series):
        rows = [[d["xlabel"]] + [s["label"] for s in series]]
        for i in range(len(x0)):
            rows.append([x0[i]] + [s["y"][i] for s in series])
        return rows
    rows = []  # 横軸が違うデータは、続けて別々に書く
    for s in series:
        rows += [[d["xlabel"], s["label"]]] + [[a, b] for a, b in zip(s["x"], s["y"])] + [[]]
    return rows


# ================================================================ 画面
def default_dir():
    home = Path.home()
    return str(next((p for p in (home / "Documents", home / "ドキュメント", home) if p.exists()), home))


def ask_open():
    return filedialog.askopenfilename(
        title="CSVを開く", initialdir=default_dir(),
        filetypes=[("CSV / テキスト", "*.csv *.tsv *.txt"), ("すべてのファイル", "*.*")])


def ask_save(prefix):
    return filedialog.asksaveasfilename(
        title="CSVで保存", defaultextension=".csv", initialdir=default_dir(),
        initialfile=f"{prefix}_{datetime.datetime.now():%Y%m%d_%H%M%S}.csv",
        filetypes=[("CSV", "*.csv"), ("すべてのファイル", "*.*")])


def choose_columns(app, header, rows, specs):
    """列を選ぶ小さな画面を出す。specs=[(ラベル, 初期の列番号(0始まり)), ...]。戻り値: 列番号のリスト / キャンセルなら None"""
    ctk = M.ctk
    ncol = max(len(r) for r in rows)
    names = [(header[i] if header and i < len(header) and header[i].strip() else f"列{i + 1}") for i in range(ncol)]
    values = [f"{i + 1}: {n}" for i, n in enumerate(names)]
    top = ctk.CTkToplevel(app)
    top.title("CSVの列を選ぶ")
    top.geometry("620x440")
    top.transient(app)
    result = {"v": None}

    ctk.CTkLabel(top, text="使う列を選んでください (先頭の数行を表示しています)",
                 font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=16, pady=(14, 4))
    box = ctk.CTkTextbox(top, height=150, font=ctk.CTkFont(family="Consolas", size=12), wrap="none")
    box.pack(fill="x", padx=16, pady=4)
    shown = ([header] if header else []) + rows[:7]
    box.insert("1.0", "\n".join("  |  ".join(c[:14] for c in r) for r in shown))
    box.configure(state="disabled")
    menus = []
    for label, default in specs:
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=4)
        ctk.CTkLabel(row, text=label, width=110, anchor="w").pack(side="left")
        om = ctk.CTkOptionMenu(row, values=values, width=300)
        om.set(values[min(default, ncol - 1)])
        om.pack(side="left")
        menus.append(om)

    def ok():
        result["v"] = [int(m.get().split(":")[0]) - 1 for m in menus]
        top.destroy()

    btns = ctk.CTkFrame(top, fg_color="transparent")
    btns.pack(side="bottom", fill="x", padx=16, pady=14)
    ctk.CTkButton(btns, text="OK", width=110, command=ok).pack(side="right")
    ctk.CTkButton(btns, text="キャンセル", width=110, fg_color="gray40", hover_color="gray30",
                  command=top.destroy).pack(side="right", padx=8)
    top.after(150, lambda: (top.lift(), top.focus_force()))
    top.wait_window()
    return result["v"]


def settings_dialog(app):
    ctk = M.ctk
    top = ctk.CTkToplevel(app)
    top.title("CSV設定")
    top.geometry("460x500")
    top.transient(app)
    widgets = {}

    def section(text):
        ctk.CTkLabel(top, text=text, font=ctk.CTkFont(weight="bold"),
                     text_color=M.ACCENT).pack(anchor="w", padx=18, pady=(14, 2))

    def option(label, key, values):
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=3)
        ctk.CTkLabel(row, text=label, width=110, anchor="w").pack(side="left")
        om = ctk.CTkOptionMenu(row, values=values, width=270)
        om.set(CFG[key] if CFG[key] in values else values[0])
        om.pack(side="left")
        widgets[key] = om

    section("読み込み")
    option("区切り文字", "in_delim", list(IN_DELIMS))
    option("小数点", "in_dec", IN_DEC)
    option("文字コード", "in_enc", IN_ENC)
    section("保存")
    option("区切り文字", "out_delim", list(OUT_DELIMS))
    option("小数点", "out_dec", OUT_DEC)
    option("文字コード", "out_enc", OUT_ENC)
    ctk.CTkLabel(top, justify="left", wraplength=420, font=ctk.CTkFont(size=12), text_color="gray60",
                 text="・日本語版Excelで開く: カンマ + ピリオド + UTF-8 (BOM付き)\n"
                      "・ドイツ語版Excelで開く: セミコロン + カンマ + UTF-8 (BOM付き)\n"
                      "・読み込みは、通常は「自動判定」で大丈夫です。").pack(anchor="w", padx=18, pady=(14, 4))

    def ok():
        for k, w in widgets.items():
            CFG[k] = w.get()
        save_settings()
        top.destroy()

    def reset():
        for k, w in widgets.items():
            w.set(DEFAULT_CFG[k])

    btns = ctk.CTkFrame(top, fg_color="transparent")
    btns.pack(side="bottom", fill="x", padx=18, pady=14)
    ctk.CTkButton(btns, text="OK", width=100, command=ok).pack(side="right")
    ctk.CTkButton(btns, text="初期値に戻す", width=110, fg_color="gray40", hover_color="gray30",
                  command=reset).pack(side="right", padx=8)
    top.after(150, lambda: (top.lift(), top.focus_force()))


# ---------------------------------------------------------------- 解析画面
def run_dft_from_text(app, raw):
    """貼り付けと同じ処理 (on_paste の、クリップボードを読む部分以降)"""
    m = M
    if app.busy:
        return
    try:
        x = m.parse_clipboard(raw, app.mode.get().startswith("2"))
    except ValueError as e:
        app.set_status(str(e), m.NG)
        return
    N = len(x)
    if not (m.MIN_N <= N <= m.MAX_N):
        app.set_status(f"データ数 {N} は範囲外です ({m.MIN_N}〜{m.MAX_N})", m.NG)
        return
    app.busy = True
    for b in (app.btn_paste, app.btn_copy, app.btn_copy_rank, app.btn_all, app.btn_none):
        b.configure(state="disabled")
    app.progress.set(0)
    app.set_status(f"N = {N} を計算中…")
    threading.Thread(target=app._worker, args=(x, bool(app.chk_fold.get())), daemon=True).start()


def open_csv_main(app):
    path = ask_open()
    if not path:
        return
    try:
        rows, info = read_csv(path)
    except Exception as e:  # noqa: BLE001
        app.set_status(f"CSVを読めませんでした: {e}", M.NG)
        return
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        app.set_status("CSVにデータがありません", M.NG)
        return
    header = rows[0] if has_header(rows) else None
    body = rows[1:] if header else rows
    ncol = max(len(r) for r in rows)
    two = app.mode.get().startswith("2")
    if two:
        specs = [("実部の列", 0), ("虚部の列", 1)]
        if ncol < 2:
            app.set_status("「2列 (実部・虚部)」モードですが、CSVに列が1つしかありません", M.NG)
            return
    else:
        specs = [("データの列", ncol - 1 if ncol > 1 else 0)]  # x,y のCSVなら、右の列が値
    cols = list(range(len(specs))) if ncol == len(specs) else choose_columns(app, header, body, specs)
    if cols is None:
        return
    text = "\n".join("\t".join((r[c] if c < len(r) else "") for c in cols) for r in body)
    app.set_status(f"CSVを読み込みました: {Path(path).name} ({len(body)} 行 / {info})", M.OK)
    run_dft_from_text(app, text)


def save_csv_main(app, what="result"):
    if app.X is None:
        app.set_status("先に「貼り付けて計算」か「CSV読込」を実行してください", M.NG)
        return
    path = ask_save("dft_result" if what == "result" else "dft_ranking")
    if not path:
        return
    try:
        write_csv(path, result_rows(app) if what == "result" else ranking_rows(app))
        app.set_status(f"CSVに保存しました: {Path(path).name}", M.OK)
    except Exception as e:  # noqa: BLE001
        M.log_update_error("csv_io.save_main", traceback.format_exc())
        app.set_status(f"保存に失敗しました: {e}", M.NG)


def install_main(app):
    ctk = M.ctk
    parent = app.btn_copy.master
    row = ctk.CTkFrame(parent, fg_color="transparent")
    row.pack(padx=20, pady=(2, 4), fill="x", after=app.btn_copy)
    kw = dict(height=30, font=ctk.CTkFont(size=12))
    ctk.CTkButton(row, text="📂 CSV読込", command=lambda: open_csv_main(app), **kw).pack(
        side="left", expand=True, fill="x", padx=(0, 3))
    ctk.CTkButton(row, text="💾 CSV保存", command=lambda: save_csv_main(app), **kw).pack(
        side="left", expand=True, fill="x", padx=3)
    ctk.CTkButton(row, text="⚙", width=34, fg_color="gray35", hover_color="gray25",
                  command=lambda: settings_dialog(app), **kw).pack(side="left", padx=(3, 0))
    # ランキング表の保存 (ランキング表の下のボタン列)
    bar = app.btn_copy_rank.master
    ctk.CTkButton(bar, text="ランキングをCSV保存", width=160, height=30,
                  command=lambda: save_csv_main(app, "ranking")).pack(side="left", padx=4)


# ---------------------------------------------------------------- 谷の幅ツール
def install_valley(app):
    for name in ("valley_tool", "valley_tool_min"):  # 微分の方式 / 最小値の方式、どちらのタブにも付ける
        t = getattr(app, name, None)
        if t is not None:
            _install_valley_one(app, t)


def _install_valley_one(app, t):
    ctk = M.ctk

    def open_csv():
        path = ask_open()
        if not path:
            return
        try:
            rows, info = read_csv(path)
        except Exception as e:  # noqa: BLE001
            t.say(f"CSVを読めませんでした: {e}", False)
            return
        t.load_text(rows_to_text(rows))
        t.info.configure(text=t.info.cget("text") + f"\n{Path(path).name}\n{info}")

    def save(kind):
        if t.parsed is None or not t.valleys:
            t.say("先に解析を実行してください (谷が見つかっている必要があります)", False)
            return
        text = t.aligned_text() if kind == "aligned" else t.list_text()
        if text is None:
            return
        path = ask_save("valley_aligned" if kind == "aligned" else "valley_list")
        if not path:
            return
        try:
            write_csv(path, tab_text_to_rows(text))
            t.say(f"CSVに保存しました: {Path(path).name}", True)
        except Exception as e:  # noqa: BLE001
            M.log_update_error("csv_io.save_valley", traceback.format_exc())
            t.say(f"保存に失敗しました: {e}", False)

    row = ctk.CTkFrame(t.btn_paste.master, fg_color="transparent")
    row.pack(fill="x", padx=6, pady=(0, 8), after=t.btn_paste)
    ctk.CTkButton(row, text="📂 CSVを開く", height=32, command=open_csv).pack(side="left", expand=True, fill="x")
    ctk.CTkButton(row, text="⚙", width=34, height=32, fg_color="gray35", hover_color="gray25",
                  command=lambda: settings_dialog(app)).pack(side="left", padx=(4, 0))
    b1 = ctk.CTkButton(t.btn_list.master, text="💾  行をそろえてCSV保存", height=32, command=lambda: save("aligned"))
    b1.pack(fill="x", padx=6, pady=(0, 4), after=t.btn_list)
    b2 = ctk.CTkButton(t.btn_list.master, text="💾  谷ごとの一覧をCSV保存", height=32, command=lambda: save("list"))
    b2.pack(fill="x", padx=6, pady=(0, 6), after=b1)


# ---------------------------------------------------------------- グラフ作成ツール
def install_graph(app):
    g = getattr(app, "graph_tool", None)
    if g is None or not hasattr(g, "current_series"):
        return
    ctk = M.ctk

    def save():
        if app.X is None:
            g.msg.configure(text="データがありません。先に計算してください", text_color=M.NG)
            return
        d = g.current_series()
        if "msg" in d:
            g.msg.configure(text=d["msg"], text_color=M.NG)
            return
        path = ask_save("graph_data")
        if not path:
            return
        try:
            write_csv(path, series_rows(d))
            g.msg.configure(text=f"CSVに保存しました\n{path}", text_color=M.OK)
        except Exception as e:  # noqa: BLE001
            M.log_update_error("csv_io.save_graph", traceback.format_exc())
            g.msg.configure(text=f"保存に失敗しました: {e}", text_color=M.NG)

    row = ctk.CTkFrame(g.msg.master, fg_color="transparent")
    row.pack(fill="x", padx=6, pady=(0, 4), before=g.msg)
    ctk.CTkButton(row, text="💾  グラフのデータをCSV保存", height=32, command=save).pack(
        side="left", expand=True, fill="x")
    ctk.CTkButton(row, text="⚙", width=34, height=32, fg_color="gray35", hover_color="gray25",
                  command=lambda: settings_dialog(app)).pack(side="left", padx=(4, 0))


def install(app):
    app.csv_api = dict(write=write_csv, ask_save=ask_save, ask_open=ask_open, read=read_csv)  # 他のツールがCSV設定を使えるようにする
    install_main(app)
    for fn in (install_valley, install_graph):  # 他の更新ファイルが無くても、解析画面のCSVは使えるようにする
        try:
            fn(app)
        except Exception:  # noqa: BLE001
            M.log_update_error(f"csv_io.{fn.__name__}", traceback.format_exc())


def apply(m):
    global M
    M = m
    load_settings()
    m.HOOKS["init"].append(install)
