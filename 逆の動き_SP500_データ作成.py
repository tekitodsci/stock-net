# =============================================================
# 「逆の動きさがし」用のデータを作るスクリプト（Google Colab用）
#
# S&P500 の構成銘柄（約500）と参考のETFについて、週ごとの値動きの相関を計算し、
# 「逆に動きやすい相手」をまとめた opposites.json を作ります。
#
# 使い方
# 1. https://colab.research.google.com/ で「ノートブックを新規作成」
# 2. このファイルの中身をすべて1つのセルに貼る
# 3. ▶（実行）を押す。5〜15分ほどで opposites.json がダウンロードされます
# 4. 「逆の動きさがし」のページで、そのファイルを読み込む
#
# データの出どころ：構成銘柄は Wikipedia の「List of S&P 500 companies」、
# 株価は Yahoo Finance（yfinance 経由）。ファイルには株価そのものは入れず、相関の値だけを書き出します。
# =============================================================

期間 = "3y"          # 取得する期間
上位件数 = 12        # 銘柄ごとに残す「逆に動く相手」の数
参考ETF = {          # 株以外の値動きの参考。インバース型・レバレッジ型は入れない
    "SPY": "S&P500 ETF", "GLD": "金 ETF", "TLT": "米国長期国債 ETF", "IEF": "米国中期国債 ETF",
    "UUP": "米ドル指数 ETF", "USO": "原油 ETF", "VNQ": "米国不動産 ETF", "EFA": "先進国株（米国以外）ETF",
    "EEM": "新興国株 ETF", "EWJ": "日本株 ETF",
}

import io, json, math, datetime
import numpy as np
import pandas as pd


def compute(close: pd.DataFrame, meta: dict, market: str = "SPY", top: int = 12) -> dict:
    """終値（列＝銘柄、行＝日付）から、逆の動きのデータを作る。"""
    wk = close.sort_index().resample("W-FRI").last()
    ret = np.log(wk / wk.shift(1)).iloc[1:]
    ok = ret.notna().mean() >= 0.8                 # 8割以上の週がそろっている銘柄だけ
    ret = ret.loc[:, ok]
    codes = list(ret.columns)
    m = ret[market]
    # 市場（SPY）の動きを差し引いた残り（残差）
    beta = ret.apply(lambda x: x.cov(m) / m.var())
    resid = ret - np.outer(m.fillna(0), beta.values)
    resid = resid.where(ret.notna())
    half = len(ret) // 2

    def corr(df):
        return df.corr(min_periods=max(20, len(df) // 3)).reindex(index=codes, columns=codes).to_numpy()

    C, C1, C2 = corr(ret), corr(ret.iloc[:half]), corr(ret.iloc[half:])
    R, R1, R2 = corr(resid), corr(resid.iloc[:half]), corr(resid.iloc[half:])
    n = len(codes)

    def score(A, A1, A2):
        # 全期間・前半・後半のうち、いちばん弱い（ゼロに近い）値。どの時期でも逆なら大きくマイナスになる
        S = np.fmax(np.fmax(A, A1), A2)
        S[np.isnan(S)] = 1.0
        np.fill_diagonal(S, 1.0)
        return S

    S, SR = score(C, C1, C2), score(R, R1, R2)
    r3 = lambda v: None if (v is None or not np.isfinite(v)) else round(float(v), 3)

    def lists(S, A, A1, A2):
        out = []
        for i in range(n):
            order = np.argsort(S[i])[:top]
            out.append([[int(j), r3(A[i, j]), r3(A1[i, j]), r3(A2[i, j])] for j in order if S[i, j] < 0])
        return out

    def pairs(S, A, A1, A2, k=60):
        iu = np.triu_indices(n, 1)
        s = S[iu]
        idx = np.argsort(s)[:k]
        return [[int(iu[0][t]), int(iu[1][t]), r3(A[iu[0][t], iu[1][t]]), r3(A1[iu[0][t], iu[1][t]]), r3(A2[iu[0][t], iu[1][t]])] for t in idx if s[t] < 0]

    mi = codes.index(market)
    tickers = []
    for i, c in enumerate(codes):
        name, sector = meta.get(c, (c, ""))
        tickers.append({"code": c, "name": name, "sector": sector, "mkt": r3(C[i, mi]), "beta": r3(beta[c]),
                        "chg": r3(float(np.exp(ret[c].sum(skipna=True)) - 1))})
    return {
        "title": "逆の動きさがし（S&P500）",
        "generated": datetime.date.today().isoformat(),
        "source": "構成銘柄：Wikipedia「List of S&P 500 companies」／株価：Yahoo Finance（yfinance）",
        "from": str(ret.index[0].date()), "to": str(ret.index[-1].date()), "weeks": int(len(ret)),
        "split": str(ret.index[half].date()),
        "tickers": tickers,
        "neg": lists(S, C, C1, C2),
        "negRes": lists(SR, R, R1, R2),
        "pairs": pairs(S, C, C1, C2),
        "pairsRes": pairs(SR, R, R1, R2),
    }


if __name__ == "__main__":
    try:
        import yfinance as yf
    except ImportError:
        import subprocess, sys
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "yfinance", "lxml"], check=True)
        import yfinance as yf
    import requests

    print("S&P500の構成銘柄を取得しています…")
    html = requests.get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
                        headers={"User-Agent": "Mozilla/5.0 (stock-net data script)"}, timeout=30).text
    sp = pd.read_html(io.StringIO(html))[0]
    sp["code"] = sp["Symbol"].str.replace(".", "-", regex=False)
    meta = {r.code: (r.Security, r["GICS Sector"]) for _, r in sp.iterrows()}
    for c, nm in 参考ETF.items():
        meta[c] = (nm, "ETF（参考）")
    codes = list(meta.keys())

    print(f"{len(codes)}銘柄の株価を取得しています（期間：{期間}）。数分かかります…")
    frames = []
    for k in range(0, len(codes), 100):
        part = codes[k:k + 100]
        df = yf.download(part, period=期間, interval="1d", auto_adjust=True, progress=False, threads=True)["Close"]
        if isinstance(df, pd.Series):
            df = df.to_frame(part[0])
        frames.append(df)
        print(f"  {min(k + 100, len(codes))}/{len(codes)}")
    close = pd.concat(frames, axis=1)
    close = close.loc[:, ~close.columns.duplicated()]

    print("相関を計算しています…")
    out = compute(close, meta, top=上位件数)
    with open("opposites.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"できました：{len(out['tickers'])}銘柄、{out['from']}〜{out['to']}（{out['weeks']}週）")
    try:
        from google.colab import files
        files.download("opposites.json")
    except Exception:
        print("opposites.json を保存しました（左のファイル一覧からダウンロードできます）")
