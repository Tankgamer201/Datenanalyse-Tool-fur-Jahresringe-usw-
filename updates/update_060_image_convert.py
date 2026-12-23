"""画像変換ツール (更新ファイル): HEIC / JPEG → PNG

事前に update_020_graph_tool.py (右上のタブ機能) が updates フォルダに入っている必要があります。
入れて起動し直すと、右上のタブに「🖼 画像変換」が追加されます。

使い方:
  1. 「ファイルを追加」または「フォルダを追加」で、HEIC / JPEG の画像を選ぶ (複数まとめて可)
  2. 出力先 (元と同じフォルダ / 別のフォルダ) などを選ぶ
  3. 「PNGに変換」を押す

変換のとき:
  - 写真の向き (EXIF) を反映して、正しい向きの画像にする
  - 解像度 (DPI) と色情報 (ICCプロファイル) を引き継ぐ (設定でオフにできる)
  - 同じ名前のPNGがあるときは、連番を付ける / 上書き / スキップ から選べる
  - PNGは可逆圧縮なので、画質は劣化しない (JPEG・HEICで失われた情報が戻るわけではない)

HEICを扱うには、追加ライブラリ pillow-heif が必要です。
入っていないときは、変換を押したときに、インストールするかどうかを聞きます (インターネット接続が必要)。
"""
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

DESCRIPTION = "画像変換ツール (HEIC / JPEG を PNG に変換)"
MIN_API = 1

PAGE_CONV = "🖼 画像変換"
M = None  # apply() で dft_app 本体のモジュールが入る

EXTS = {".jpg", ".jpeg", ".jpe", ".jfif", ".heic", ".heif"}
HEIC_EXTS = {".heic", ".heif"}
OPEN_TYPES = ("*.jpg *.JPG *.jpeg *.JPEG *.jpe *.jfif *.heic *.HEIC *.heif *.HEIF")
OUT_SAME, OUT_OTHER = "元のファイルと同じフォルダ", "別のフォルダを指定"
EXISTS_CHOICES = ["連番を付ける (_1, _2…)", "上書きする", "スキップする"]
LEVEL_CHOICES = {"標準 (速さと大きさのバランス)": 6, "速い (ファイルは大きめ)": 1, "小さい (時間がかかる)": 9}


# ================================================================ HEIC対応
def register_heif():
    """pillow-heif が使えれば、PIL に HEIC の読み込みを登録する。使えたら True。"""
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        return True
    except Exception:  # noqa: BLE001
        return False


def pip_install_heif():
    """pillow-heif をインストールする。戻り値: (成功したか, 出力の最後の行)"""
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):  # ウィンドウなしの起動のときは、同じ場所の python.exe を使う
        alt = Path(exe).with_name("python.exe")
        exe = str(alt) if alt.exists() else exe
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # 黒い画面を出さない
    try:
        p = subprocess.run([exe, "-m", "pip", "install", "--upgrade", "pillow-heif"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=600, **kw)
        tail = (p.stdout.strip().splitlines() or p.stderr.strip().splitlines() or [""])[-1]
        if p.returncode != 0:
            tail = (p.stderr.strip().splitlines() or [tail])[-1]
        return p.returncode == 0, tail
    except Exception as e:  # noqa: BLE001
        return False, str(e)


# ================================================================ 変換 (GUIに依存しない部分)
def unique_path(path):
    path = Path(path)
    if not path.exists():
        return path
    i = 1
    while True:
        cand = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not cand.exists():
            return cand
        i += 1


def convert_file(src, out_dir=None, exif_fix=True, keep_dpi=True, keep_icc=True, keep_exif=False,
                 level=6, on_exists="number"):
    """1枚を PNG に変換する。戻り値: (出力パス または None(スキップ), (幅, 高さ))"""
    from PIL import Image, ImageOps

    src = Path(src)
    if src.suffix.lower() in HEIC_EXTS and not register_heif():
        raise RuntimeError("HEICを開くには pillow-heif が必要です")
    im = Image.open(src)
    im.load()
    dpi = im.info.get("dpi")
    icc = im.info.get("icc_profile")
    if exif_fix:
        try:
            im = ImageOps.exif_transpose(im)  # 写真の向き (EXIF) を反映して、向きの情報は消す
        except Exception:  # noqa: BLE001
            pass
    exif = None
    if keep_exif:
        try:
            exif = im.getexif()
        except Exception:  # noqa: BLE001
            exif = None
    if im.mode not in ("RGB", "RGBA", "L", "LA", "I;16", "1"):  # CMYK・パレットなどは、PNGで扱える形にする
        im = im.convert("RGBA" if "transparency" in im.info or im.mode in ("PA", "RGBa") else "RGB")
    dest = Path(out_dir or src.parent) / (src.stem + ".png")
    if dest.exists():
        if on_exists == "skip":
            return None, im.size
        if on_exists == "number":
            dest = unique_path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    kw = dict(compress_level=int(level))
    if keep_dpi and dpi and all(d and d > 1 for d in dpi[:2]):
        kw["dpi"] = (float(dpi[0]), float(dpi[1]))
    if keep_icc and icc:
        kw["icc_profile"] = icc
    if exif:
        kw["exif"] = exif
    try:
        im.save(dest, "PNG", **kw)
    except Exception:  # noqa: BLE001
        kw.pop("exif", None)  # 撮影情報が保存できない形式のときは、省いて保存する
        im.save(dest, "PNG", **kw)
    return dest, im.size


def collect_files(folder, subfolders=False):
    folder = Path(folder)
    it = folder.rglob("*") if subfolders else folder.glob("*")
    return sorted(p for p in it if p.is_file() and p.suffix.lower() in EXTS)


# ================================================================ 画面
class ConvertTool:
    def __init__(self, app, page, m):
        self.app, self.m, self.ctk = app, m, m.ctk
        self.items = []  # [{"path": Path, "status": str, "out": Path|None}]
        self.out_dir = None
        self.busy = False
        self.heic_ok = register_heif()
        ctk = self.ctk

        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(0, weight=1)
        panel = ctk.CTkScrollableFrame(page, width=290, label_text="設定")
        panel.grid(row=0, column=0, sticky="nsw", padx=(0, 8))
        self.panel = panel

        def label(text, bold=False):
            ctk.CTkLabel(panel, text=text, font=ctk.CTkFont(weight="bold" if bold else "normal"),
                         text_color=m.ACCENT if bold else "gray70").pack(anchor="w", padx=6, pady=(10, 2))

        label("① 変換する画像", bold=True)
        ctk.CTkButton(panel, text="➕  ファイルを追加", height=38, font=ctk.CTkFont(size=14, weight="bold"),
                      command=self.add_files).pack(fill="x", padx=6, pady=(2, 4))
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=2)
        ctk.CTkButton(row, text="📁 フォルダを追加", height=30, command=self.add_folder).pack(
            side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(row, text="🗑 一覧を消す", height=30, fg_color="gray35", hover_color="gray25",
                      command=self.clear).pack(side="left", expand=True, fill="x", padx=(3, 0))
        self.chk_sub = ctk.CTkCheckBox(panel, text="フォルダの中のフォルダも含める")
        self.chk_sub.pack(anchor="w", padx=6, pady=(4, 2))
        self.heic_lbl = ctk.CTkLabel(panel, text="", font=ctk.CTkFont(size=12), justify="left", wraplength=250)
        self.heic_lbl.pack(anchor="w", padx=6, pady=(2, 0))
        self._update_heic_label()

        label("② 出力先", bold=True)
        self.w_out = ctk.CTkOptionMenu(panel, values=[OUT_SAME, OUT_OTHER], command=self.on_out)
        self.w_out.pack(fill="x", padx=6, pady=(0, 2))
        self.out_lbl = ctk.CTkLabel(panel, text="", font=ctk.CTkFont(size=12), text_color="gray70",
                                    justify="left", wraplength=250)
        self.out_lbl.pack(anchor="w", padx=6)
        ctk.CTkLabel(panel, text="同じ名前のPNGがあるとき", anchor="w", text_color="gray70",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=6, pady=(6, 0))
        self.w_exists = ctk.CTkOptionMenu(panel, values=EXISTS_CHOICES)
        self.w_exists.pack(fill="x", padx=6, pady=(0, 2))

        label("③ 変換のオプション", bold=True)
        self.chk_exif = ctk.CTkCheckBox(panel, text="写真の向き (EXIF) を反映する")
        self.chk_exif.select()
        self.chk_exif.pack(anchor="w", padx=6, pady=3)
        self.chk_dpi = ctk.CTkCheckBox(panel, text="解像度 (DPI) を引き継ぐ")
        self.chk_dpi.select()
        self.chk_dpi.pack(anchor="w", padx=6, pady=3)
        self.chk_icc = ctk.CTkCheckBox(panel, text="色情報 (ICCプロファイル) を引き継ぐ")
        self.chk_icc.select()
        self.chk_icc.pack(anchor="w", padx=6, pady=3)
        self.chk_meta = ctk.CTkCheckBox(panel, text="撮影情報 (EXIF・位置情報など) も残す")
        self.chk_meta.pack(anchor="w", padx=6, pady=3)
        ctk.CTkLabel(panel, text="PNGの圧縮", anchor="w", text_color="gray70",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=6, pady=(6, 0))
        self.w_level = ctk.CTkOptionMenu(panel, values=list(LEVEL_CHOICES))
        self.w_level.pack(fill="x", padx=6, pady=(0, 4))

        label("④ 変換", bold=True)
        self.btn_go = ctk.CTkButton(panel, text="🔄  PNGに変換", height=44, font=ctk.CTkFont(size=15, weight="bold"),
                                    fg_color="#2e8b57", hover_color="#256f46", command=self.convert)
        self.btn_go.pack(fill="x", padx=6, pady=(2, 4))
        self.bar = ctk.CTkProgressBar(panel)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=6, pady=(2, 4))
        self.msg = ctk.CTkLabel(panel, text="", justify="left", wraplength=250, font=ctk.CTkFont(size=12))
        self.msg.pack(anchor="w", padx=6, pady=(2, 4))
        self.btn_ring = ctk.CTkButton(panel, text="🌳  年輪幅ツールで開く", height=32, state="disabled",
                                      fg_color="gray35", hover_color="gray25", command=self.open_in_ring)
        self.btn_ring.pack(fill="x", padx=6, pady=(2, 10))

        # ---- 右: 一覧
        box = ctk.CTkFrame(page, corner_radius=10)
        box.grid(row=0, column=1, sticky="nsew")
        box.grid_columnconfigure(0, weight=1)
        box.grid_rowconfigure(1, weight=1)
        self.count = ctk.CTkLabel(box, text="", anchor="w", font=ctk.CTkFont(size=13))
        self.count.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 2))
        cols = ("name", "fmt", "size", "status")
        heads = ("ファイル", "形式", "大きさ", "状態 / 出力先")
        widths = (190, 56, 86, 300)
        self.tree = ttk.Treeview(box, columns=cols, show="headings", style="Rank.Treeview", selectmode="extended")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="w" if c in ("name", "status") else "center")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        sbx = ttk.Scrollbar(box, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.tree.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(0, 0))
        sb.grid(row=1, column=1, sticky="ns", padx=(0, 6))
        sbx.grid(row=2, column=0, sticky="ew", padx=(8, 0), pady=(0, 6))
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<BackSpace>", lambda e: self.remove_selected())
        ctk.CTkLabel(box, text="一覧で選んで Delete キーを押すと、一覧から外せます", anchor="w", text_color="gray60",
                     font=ctk.CTkFont(size=11)).grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.on_out()
        self.refresh()

    # ---------- 共通
    def say(self, text, ok=None):
        color = self.m.OK if ok is True else self.m.NG if ok is False else "gray70"
        self.msg.configure(text=text, text_color=color)

    def on_show(self):
        pass

    def _update_heic_label(self):
        if self.heic_ok:
            self.heic_lbl.configure(text="HEIC: 変換できます", text_color=self.m.OK)
        else:
            self.heic_lbl.configure(text="HEIC: 追加ライブラリ (pillow-heif) が必要です。変換を押すと、インストールを案内します",
                                    text_color="#ffb74d")

    def on_out(self, *_):
        if self.w_out.get() == OUT_OTHER:
            if self.out_dir is None:
                d = filedialog.askdirectory(title="PNGの出力先フォルダを選ぶ")
                if d:
                    self.out_dir = Path(d)
                else:
                    self.w_out.set(OUT_SAME)
            self.out_lbl.configure(text=str(self.out_dir) if self.out_dir and self.w_out.get() == OUT_OTHER else "")
        else:
            self.out_lbl.configure(text="")

    # ---------- 一覧
    def add_files(self):
        home = Path.home()
        init = next((p for p in (home / "Pictures", home / "Documents", home) if p.exists()), home)
        paths = filedialog.askopenfilenames(title="HEIC / JPEG を選ぶ", initialdir=str(init),
                                            filetypes=[("HEIC / JPEG", OPEN_TYPES), ("すべてのファイル", "*.*")])
        if paths:
            self.add_paths(paths)

    def add_folder(self):
        d = filedialog.askdirectory(title="画像が入っているフォルダを選ぶ")
        if not d:
            return
        files = collect_files(d, bool(self.chk_sub.get()))
        if not files:
            self.say("そのフォルダに HEIC / JPEG はありませんでした", False)
            return
        self.add_paths(files)

    def add_paths(self, paths):
        have = {it["path"] for it in self.items}
        added = skipped = 0
        for p in paths:
            p = Path(p)
            if p in have:
                skipped += 1
            elif p.suffix.lower() in EXTS:
                self.items.append(dict(path=p, status="待機中", out=None))
                have.add(p)
                added += 1
            else:
                skipped += 1
        self.refresh()
        self.say(f"{added} 枚を追加しました" + (f" ({skipped} 枚は追加済み・対象外のため除外)" if skipped else ""), added > 0)

    def clear(self):
        if self.busy:
            return
        self.items.clear()
        self.refresh()
        self.btn_ring.configure(state="disabled")

    def remove_selected(self):
        if self.busy:
            return
        sel = {int(i[1:]) for i in self.tree.selection()}
        self.items = [it for k, it in enumerate(self.items) if k not in sel]
        self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for k, it in enumerate(self.items):
            p = it["path"]
            self.tree.insert("", "end", iid=f"f{k}", values=(p.name, p.suffix.lstrip(".").upper(), it.get("size", ""),
                                                             it["status"]))
        n = len(self.items)
        heic = sum(1 for it in self.items if it["path"].suffix.lower() in HEIC_EXTS)
        self.count.configure(text=f"{n} 枚 (HEIC {heic} 枚 / JPEG {n - heic} 枚)" if n else
                             "「ファイルを追加」か「フォルダを追加」で、変換する画像を選んでください")

    # ---------- 変換
    def convert(self):
        if self.busy:
            return
        if not self.items:
            self.say("変換する画像がありません", False)
            return
        need_heic = any(it["path"].suffix.lower() in HEIC_EXTS for it in self.items)
        if need_heic and not self.heic_ok:
            if not self.heic_ok:
                self.heic_ok = register_heif()
            if not self.heic_ok:
                self.offer_install()
                return
        self._start()

    def offer_install(self):
        ok = messagebox.askyesno(
            "HEICの変換に必要なライブラリ",
            "HEICの変換には、追加ライブラリ (pillow-heif) が必要です。\n"
            "今すぐインストールしますか? (インターネット接続が必要です。数十秒かかります)")
        if not ok:
            self.say("HEICは変換できません (pillow-heif が未インストール)。JPEGだけを変換する場合は、HEICを一覧から外してください", False)
            return
        self.busy = True
        self.btn_go.configure(state="disabled")
        self.bar.configure(mode="indeterminate")
        self.bar.start()
        self.say("pillow-heif をインストールしています…")

        def work():
            ok, tail = pip_install_heif()
            self.app.after(0, self._after_install, ok, tail)

        threading.Thread(target=work, daemon=True).start()

    def _after_install(self, ok, tail):
        self.bar.stop()
        self.bar.configure(mode="determinate")
        self.bar.set(0)
        self.busy = False
        self.btn_go.configure(state="normal")
        if ok and register_heif():
            self.heic_ok = True
            self._update_heic_label()
            self.say("インストールしました。もう一度「PNGに変換」を押してください", True)
        elif ok:
            self.say("インストールしましたが、読み込めませんでした。アプリを起動し直して、もう一度試してください", False)
        else:
            self.say(f"インストールに失敗しました: {tail}\nコマンドプロンプトで  pip install pillow-heif  を実行してください", False)

    def _start(self):
        opts = dict(
            exif_fix=bool(self.chk_exif.get()), keep_dpi=bool(self.chk_dpi.get()),
            keep_icc=bool(self.chk_icc.get()), keep_exif=bool(self.chk_meta.get()),
            level=LEVEL_CHOICES[self.w_level.get()],
            on_exists="overwrite" if self.w_exists.get().startswith("上書き") else
            "skip" if self.w_exists.get().startswith("スキップ") else "number")
        out_dir = self.out_dir if self.w_out.get() == OUT_OTHER and self.out_dir else None
        self.busy = True
        self.btn_go.configure(state="disabled")
        self.btn_ring.configure(state="disabled")
        self.bar.set(0)
        todo = [k for k, it in enumerate(self.items) if not it["status"].startswith("✔")]
        if not todo:  # すべて変換済みなら、もう一度やり直せるようにする
            todo = list(range(len(self.items)))
        for k in todo:
            self.items[k]["status"] = "待機中"
        self.refresh()
        self.say(f"{len(todo)} 枚を変換しています…")

        def work():
            done = skipped = failed = 0
            for n, k in enumerate(todo, start=1):
                it = self.items[k]
                try:
                    dest, size = convert_file(it["path"], out_dir, **opts)
                    if dest is None:
                        status, skipped = "スキップ (同じ名前のPNGがあります)", skipped + 1
                    else:
                        status, done = f"✔ {dest}", done + 1
                    res = (k, status, dest, f"{size[0]} × {size[1]}")
                except Exception as e:  # noqa: BLE001
                    failed += 1
                    why = ("画像として読み込めません (壊れている可能性があります)" if "cannot identify" in str(e)
                           else "HEICを開くには pillow-heif が必要です" if "pillow-heif" in str(e) else str(e))
                    res = (k, f"✖ 失敗: {why}", None, "")
                    self.m.log_update_error(f"image_convert: {it['path']}", traceback.format_exc())
                self.app.after(0, self._item_done, res, n / len(todo))
            self.app.after(0, self._finish, done, skipped, failed)

        threading.Thread(target=work, daemon=True).start()

    def _item_done(self, res, frac):
        k, status, dest, size = res
        self.items[k].update(status=status, out=dest, size=size)
        self.tree.item(f"f{k}", values=(self.items[k]["path"].name, self.items[k]["path"].suffix.lstrip(".").upper(),
                                        size, status))
        self.tree.see(f"f{k}")
        self.bar.set(frac)

    def _finish(self, done, skipped, failed):
        self.busy = False
        self.btn_go.configure(state="normal")
        parts = [f"変換 {done} 枚"]
        if skipped:
            parts.append(f"スキップ {skipped} 枚")
        if failed:
            parts.append(f"失敗 {failed} 枚 (一覧の「状態」を確認)")
        self.say(" / ".join(parts), failed == 0)
        if any(it.get("out") for it in self.items):
            self.btn_ring.configure(state="normal" if getattr(self.app, "ring_tool", None) else "disabled")

    def open_in_ring(self):
        rt = getattr(self.app, "ring_tool", None)
        sel = [int(i[1:]) for i in self.tree.selection()]
        outs = [self.items[k]["out"] for k in sel if self.items[k].get("out")] or \
               [it["out"] for it in self.items if it.get("out")]
        if rt is None or not outs:
            self.say("開ける画像がありません (年輪幅ツールが必要です)", False)
            return
        self.app.switch_top_tab("🌳 年輪幅ツール")
        rt.load_image_file(str(outs[0]))


def install(app, m):
    if not hasattr(app, "add_page"):
        raise RuntimeError("update_020_graph_tool.py (右上のタブ機能) が必要です。先に updates フォルダへ入れてください")
    page = m.ctk.CTkFrame(app, fg_color="transparent")
    tool = ConvertTool(app, page, m)
    app.convert_tool = tool
    app.add_page(PAGE_CONV, page, tool.on_show)


def apply(m):
    global M
    M = m
    register_heif()  # 他のツール (年輪幅ツールなど) でも HEIC を開けるようにする
    m.HOOKS["init"].append(lambda app: install(app, m))
