# =============================================================
# 「値動きのつながり」用のデータを作るスクリプト（Google Colab用）
#
# 使い方
# 1. https://colab.research.google.com/ で「ノートブックを新規作成」
# 2. このファイルの中身をすべて1つのセルに貼る
# 3. 下の「銘柄リスト」を好きに書き換える（そのままでも動きます）
# 4. 左上の ▶（実行）を押す。数十秒〜数分で stocknet.json がダウンロードされます
# 5. 「値動きのつながり」のページで、そのファイルを読み込む
#
# データの出どころ：Yahoo Finance（yfinance 経由）。調査・学習用の利用にとどめてください。
# =============================================================

# --- 銘柄リスト（コード：表示名：グループ）。行を足す・消すだけで変えられます ---
銘柄リスト = """
7203.T  トヨタ自動車      日本株
6758.T  ソニーグループ    日本株
8306.T  三菱UFJ FG        日本株
6861.T  キーエンス        日本株
7974.T  任天堂            日本株
9984.T  ソフトバンクG     日本株
8035.T  東京エレクトロン  日本株
9432.T  NTT               日本株
4502.T  武田薬品          日本株
8058.T  三菱商事          日本株
9983.T  ファーストリテイリング 日本株
6501.T  日立製作所        日本株
8766.T  東京海上HD        日本株
9020.T  JR東日本          日本株
2914.T  JT                日本株
AAPL    Apple             米国株
MSFT    Microsoft         米国株
NVDA    NVIDIA            米国株
AMZN    Amazon            米国株
GOOGL   Alphabet          米国株
META    Meta              米国株
TSLA    Tesla             米国株
AVGO    Broadcom          米国株
BRK-B   Berkshire Hathaway 米国株
JPM     JPMorgan Chase    米国株
XOM     Exxon Mobil       米国株
JNJ     Johnson & Johnson 米国株
PG      Procter & Gamble  米国株
KO      Coca-Cola         米国株
WMT     Walmart           米国株
SPY     S&P500 ETF        ETF
QQQM    NASDAQ100 ETF     ETF
VT      全世界株 ETF      ETF
1306.T  TOPIX ETF         ETF
GLD     金 ETF            ETF
TLT     米国長期国債 ETF  ETF
"""
期間 = "3y"   # 取得する期間。"1y" "2y" "3y" "5y" など

# ----------------------------------------------------------------
import json, datetime, math
try:
    import yfinance as yf
except ImportError:
    import subprocess, sys
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "yfinance"], check=True)
    import yfinance as yf

rows = []
for line in 銘柄リスト.strip().splitlines():
    parts = line.split()
    if not parts:
        continue
    code = parts[0]
    group = parts[-1] if len(parts) >= 3 else ""
    name = " ".join(parts[1:-1]) if len(parts) >= 3 else (parts[1] if len(parts) == 2 else code)
    rows.append((code, name, group))

codes = [r[0] for r in rows]
print(f"{len(codes)}銘柄の終値を取得します（期間：{期間}）…")
df = yf.download(codes, period=期間, interval="1d", auto_adjust=True, progress=False)["Close"]
if hasattr(df, "to_frame") and not hasattr(df, "columns"):
    df = df.to_frame(codes[0])
df = df.sort_index()

tickers, closes, skipped = [], [], []
for code, name, group in rows:
    if code not in df.columns or df[code].notna().sum() < 60:
        skipped.append(code)
        continue
    s = df[code]
    tickers.append({"code": code, "name": name, "group": group})
    closes.append([None if (v is None or (isinstance(v, float) and math.isnan(v))) else round(float(v), 4) for v in s.tolist()])

out = {
    "title": "値動きのつながり",
    "generated": datetime.date.today().isoformat(),
    "source": "Yahoo Finance（yfinance）",
    "dates": [d.strftime("%Y-%m-%d") for d in df.index],
    "tickers": tickers,
    "close": closes,
}
with open("stocknet.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

print(f"できました：{len(tickers)}銘柄 × {len(out['dates'])}日")
if skipped:
    print("取得できなかった銘柄（コードを確認してください）：", ", ".join(skipped))

try:
    from google.colab import files
    files.download("stocknet.json")
except Exception:
    print("stocknet.json を保存しました（左のファイル一覧からダウンロードできます）")
