"""サンプルの更新ファイルです。先頭が _ なので、今は無効です。
有効にするには、ファイル名の先頭の _ を外して、アプリを起動し直してください。
"""
DESCRIPTION = "計算完了時に、データ数と平均値をステータスに表示するサンプル"
MIN_API = 1


def apply(m):
    # m は dft_app.py 本体のモジュールです
    def show_stats(app):
        app.set_status(f"[sample] N={len(app.x)}  平均={app.x.real.mean():.6g}", "#5fd08a")

    m.HOOKS["computed"].append(show_stats)
