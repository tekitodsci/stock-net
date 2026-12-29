# =============================================================
# 「企業のつながり」用のデータを作るスクリプト（Google Colab用）
#
# EDINET（金融庁）から、直近1年ほどに出された有価証券報告書（約4,200社）を取り、
# 「大株主の状況」と「政策保有株式（特定投資株式の明細）」を抜き出して companies.json を作ります。
# 政策保有株式は、提出会社の分に加えて、銀行グループの銀行のような「最大保有会社」「次に大きい会社」の分も読みます。
#
# 使い方
# 1. EDINETでAPIキーを取る（無料）。下の APIキー に貼る
# 2. https://colab.research.google.com/ で「ノートブックを新規作成」し、このファイルの中身を1つのセルに貼って▶
# 3. Googleドライブへの接続を求められたら許可する（途中で止まっても、続きから再開できるようにするため）
# 4. 1〜3時間ほどで companies.json がダウンロードされます。止まったら、もう一度▶を押せば続きから進みます
#
# 個人の大株主は、名前を残さず人数と合計の割合だけを残します。
# 信託銀行の信託口・海外の名義人（常任代理人つき）・持株会も、つながりではなく合計の割合として残します。
# 出典：EDINET（金融庁）。市場区分・業種は日本取引所グループ「東証上場銘柄一覧」。
# =============================================================

APIキー = "ここにAPIキーを貼る"
さかのぼる日数 = 400       # この日数のあいだに出た有報のうち、各社いちばん新しいものを使う
待ち時間 = 0.3             # 1回の取得ごとに待つ秒数（EDINETに負担をかけないため）

import io, os, re, html, json, time, zipfile, datetime, unicodedata
import pandas as pd

# ---------------- 名前のそろえ方と分類 ----------------
CORP = re.compile(r"株式会社|有限会社|合同会社|合資会社|合名会社|\(株\)|\(有\)|\(同\)")
PAREN = re.compile(r"\([^()]*\)")


TAIL = re.compile(r"(\s*(※|\*|注)?\s*\d{1,2}|\s*※|\s*\*+|第\d+(回|種)[^\s]*株式|優先株式|普通株式|無限責任組合員.*)$")


def base(s):
    """記号の化け（&amp;）・全角半角・括弧・末尾の注記番号や株式の種類を取り除く。"""
    s = unicodedata.normalize("NFKC", html.unescape(html.unescape(str(s)))).strip()
    while PAREN.search(s):
        s = PAREN.sub("", s)
    for _ in range(3):
        s = TAIL.sub("", s).strip()
    return s


def clean_name(s):
    """表示用：会社の種類（株式会社など）も除いた名前。"""
    return re.sub(r"\s+", " ", CORP.sub("", base(s))).strip()


def norm(s):
    """名寄せ用のキー：会社の種類・括弧・空白・中黒などを除き、英字は大文字に。"""
    s = CORP.sub("", base(s))
    s = re.sub(r"[\s・･\.,，、'’]", "", s)
    return s.upper()


CUSTODY = re.compile(r"信託口|INTERACTIVE BROKERS|投信口|証券$|証券 |短資|証券金融|マスタートラスト|カストディ|資産管理サービス|常任代理人|STATE STREET|NORTHERN TRUST|JP ?MORGAN|"
                     r"BNY|BANK OF NEW YORK|MELLON|CITIBANK|HSBC|SSBTC|GOLDMAN|MORGAN STANLEY|BARCLAYS|UBS AG|BNP PARIBAS|"
                     r"SMBC日興証券|野村證券|大和証券|みずほ証券|楽天証券|SBI証券|松井証券|マネックス証券|auカブコム証券", re.I)
ESOP = re.compile(r"持株会")
OWN = re.compile(r"自己株|自社株")
ORG = re.compile(r"会社|銀行|生命|保険|証券|信託|金庫|財団|社団|法人|組合|基金|機構|共済|ホールディングス|グループ|"
                 r"\(株\)|\(有\)|大学|学園|学校|研究所|協会|連合会|商会|商店|工業|産業|興業|製作所|電機|電力|ガス|鉄道|政府|"
                 r"\b(INC|LTD|LIMITED|CORP|CORPORATION|COMPANY|CO|LLC|LP|L\.P|PLC|FUND|TRUST|BANK|GOVERNMENT|HOLDINGS|"
                 r"GROUP|PARTNERS|CAPITAL|MANAGEMENT|INVESTMENTS?|SA|S\.A|AG|NV|N\.V|GMBH|PTE|KK|K\.K)\b", re.I)
PLACE = re.compile(r"^\S+(都|道|府|県|市|町|村)$")   # 「横浜市」のような自治体（空白を含む個人名は除く）


def classify(raw, known_keys):
    """大株主の名前を、company / custody / esop / own / person に分ける。"""
    s = unicodedata.normalize("NFKC", html.unescape(str(raw)))
    if CUSTODY.search(CORP.sub("", base(s))):
        return "custody"
    if OWN.search(s):
        return "own"
    if ESOP.search(s):
        return "esop"
    if CUSTODY.search(s):
        return "custody"
    if norm(s) in known_keys or ORG.search(s) or PLACE.search(s.strip()):
        return "company"
    return "person"


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except Exception:
        return None


# ---------------- 有報のCSVから抜き出す ----------------
SPEC = "DetailsOfSpecifiedInvestmentEquitySecuritiesHeldForPurposesOtherThanPureInvestment"


def scope_of(el, lab):
    """明細がどの会社の分か：R=提出会社、1=最大保有会社（銀行グループの銀行など）、2=次に大きい会社。"""
    if "SecondLargest" in el or "次に大きい" in lab:
        return "2"
    if "Largest" in el or "最大保有会社" in lab:
        return "1"
    return "R"


def read_zip(content):
    """書類取得API（type=5）のzipから、本文（jpcrp）のCSVを1つの表にして返す。"""
    z = zipfile.ZipFile(io.BytesIO(content))
    frames = []
    for n in z.namelist():
        if n.lower().endswith(".csv") and "jpcrp" in os.path.basename(n):
            frames.append(pd.read_csv(io.BytesIO(z.read(n)), encoding="utf-16", sep="\t", dtype=str))
    if not frames:
        return None
    df = pd.concat(frames, ignore_index=True)
    df.columns = ["id", "label", "ctx", "rel", "cons", "pt", "unit", "unitj", "v"][: len(df.columns)]
    return df


def parse(df):
    """大株主（上位）と政策保有株式（特定投資株式の明細）を取り出す。"""
    cur = df[df["ctx"].fillna("").str.startswith("CurrentYear")]
    # 大株主：コンテキストの No1MajorShareholdersMember ごとに名前・株式数・割合を組にする
    major = {}
    for _, r in cur[cur["ctx"].str.contains("MajorShareholdersMember", na=False)].iterrows():
        m = re.search(r"No(\d+)MajorShareholdersMember", r["ctx"])
        if not m:
            continue
        d = major.setdefault(int(m.group(1)), {})
        el = r["id"].split(":")[-1]
        if el == "NameMajorShareholders":
            d["name"] = r["v"]
        elif el == "ShareholdingRatio":
            x = num(r["v"])
            if x is not None:
                d["pct"] = round(x * 100 if x <= 1 else x, 2)
        elif el == "NumberOfSharesHeld":
            d["shares"] = num(r["v"])
    majors = [dict(rank=k, **v) for k, v in sorted(major.items()) if v.get("name")]
    # 政策保有株式：明細の行（Row1Member など）ごとに銘柄・株式数・簿価・相手の保有の有無を組にする
    rows = {}
    for _, r in cur[cur["id"].str.contains(SPEC, na=False)].iterrows():
        el, lab = r["id"].split(":")[-1], str(r["label"])
        if "Deemed" in el or "みなし" in lab:
            continue
        sc = scope_of(el, lab)
        d = rows.setdefault((sc, r["ctx"]), {"scope": sc})
        if el.startswith("NameOfSecurities") or lab.startswith("銘柄"):
            d["name"] = r["v"]
        elif el.startswith("NumberOfShares") or lab.startswith("株式数"):
            d["shares"] = num(r["v"])
        elif el.startswith("BookValue") or el.startswith("CarryingAmount") or lab.startswith("貸借対照表計上額"):
            d["book"] = num(r["v"])
        elif "保有の有無" in lab or el.startswith("Whether"):
            v = unicodedata.normalize("NFKC", str(r["v"])).strip()
            d["mutual"] = 1 if v.startswith("有") else 0 if v.startswith("無") else None
    holds = [v for v in rows.values() if v.get("name")]   # 各行に scope（R/1/2）が付く
    return {"majors": majors, "holds": holds}


# ---------------- つながりの表にまとめる ----------------
MKT = {"プライム": "P", "スタンダード": "S", "グロース": "G"}


def build(docs, parsed, jpx=None):
    """docs: 書類一覧の行（会社ごとに1件）、parsed: docID→parse()の結果、jpx: 東証の銘柄一覧（任意）。"""
    jinfo = {}
    if jpx is not None:
        for _, r in jpx.iterrows():
            seg = str(r.get("市場・商品区分", ""))
            mkt = next((v for k, v in MKT.items() if k in seg), "")
            ind = str(r.get("33業種区分", "")).strip()
            jinfo[str(r["コード"]).strip()] = (mkt, "" if ind in ("-", "nan") else ind, str(r.get("銘柄名", "")))
    nodes, index = [], {}

    def add(key, row):
        if key not in index:
            index[key] = len(nodes)
            nodes.append(row)
        return index[key]

    # 有報を出した会社
    known = {}
    for d in docs:
        code = (d.get("secCode") or "")[:4]
        mkt, ind, jname = jinfo.get(code, ("", "", ""))
        i = add("E:" + d["edinetCode"], [clean_name(d["filerName"]), "c", code, mkt, ind, d["docID"], d.get("periodEnd") or ""])
        known.setdefault(norm(d["filerName"]), i)
        if jname:
            known.setdefault(norm(jname), i)
    keys = set(known)

    def node_for(raw):
        k = norm(raw)
        if not k:
            return None
        if k in known:
            return known[k]
        return add("N:" + k, [clean_name(raw), "o", "", "", "", "", ""])

    sh, cs, summary = [], [], {}
    for d in docs:
        p = parsed.get(d["docID"])
        if not p:
            continue
        ci = index["E:" + d["edinetCode"]]
        s = {"person": [0, 0.0], "custody": 0.0, "esop": 0.0}
        for m in p["majors"]:
            kind, pct = classify(m["name"], keys), m.get("pct") or 0.0
            if kind == "company":
                hi = node_for(m["name"])
                if hi is not None and hi != ci:
                    sh.append([hi, ci, m.get("pct"), m["rank"]])
            elif kind == "person":
                s["person"][0] += 1
                s["person"][1] = round(s["person"][1] + pct, 2)
            elif kind in ("custody", "esop"):
                s[kind] = round(s[kind] + pct, 2)
        summary[ci] = [s["person"][0], s["person"][1], s["custody"], s["esop"]]
        merged = {}
        for h in p["holds"]:
            ti = node_for(h["name"])
            if ti is None or ti == ci:
                continue
            m = merged.setdefault(ti, [0.0, None, set(), False])
            if h.get("book") is not None:
                m[0] += h["book"]
                m[3] = True
            if h.get("mutual") is not None:
                m[1] = max(m[1] or 0, h["mutual"])
            m[2].add(h.get("scope", "R"))
        for ti, (book, mut, scopes, has) in merged.items():
            cs.append([ci, ti, round(book / 1e6, 1) if has else None, mut, "".join(sorted(scopes))])
    return {
        "title": "企業のつながり",
        "generated": datetime.date.today().isoformat(),
        "source": "EDINET（金融庁）の有価証券報告書。市場区分・業種は日本取引所グループ「東証上場銘柄一覧」",
        "docs": len(docs),
        "nodes": nodes,          # [名前, c=有報提出会社/o=その他の団体, 証券コード, 市場P/S/G, 業種, docID, 決算期末]
        "sh": sh,                # 大株主：[株主, 会社, 割合%, 順位]
        "cs": cs,                # 政策保有：[保有する会社, 銘柄の会社, 貸借対照表計上額（百万円）, 相手も当社株を保有=1, 保有している会社 R=本体/1=最大保有会社/2=次に大きい会社]
        "summary": {str(k): v for k, v in summary.items()},  # 会社ごと：[個人の人数, 個人の割合計, 信託口などの割合計, 持株会の割合計]
    }


# ---------------- EDINETから取ってくる ----------------
if __name__ == "__main__":
    import requests
    BASE = "https://api.edinet-fsa.go.jp/api/v2"
    try:
        from google.colab import drive
        drive.mount("/content/drive")
        CACHE = "/content/drive/MyDrive/edinet_cache"
    except Exception:
        CACHE = "edinet_cache"
    os.makedirs(CACHE + "/lists", exist_ok=True)
    os.makedirs(CACHE + "/docs2", exist_ok=True)
    ses = requests.Session()

    def get(url, **params):
        params["Subscription-Key"] = APIキー
        for t in range(4):
            try:
                r = ses.get(url, params=params, timeout=60)
                if r.status_code == 200:
                    time.sleep(待ち時間)
                    return r
                if r.status_code in (401, 403):
                    raise SystemExit("APIキーが正しくないようです。EDINETで発行したキーを確かめてください。")
            except requests.RequestException:
                pass
            time.sleep(3 * (t + 1))
        return None

    # 1. 書類の一覧（日ごと）
    today = datetime.date.today()
    found = {}
    print(f"書類の一覧を{さかのぼる日数}日分見ています…")
    for k in range(さかのぼる日数):
        day = (today - datetime.timedelta(days=k)).isoformat()
        path = f"{CACHE}/lists/{day}.json"
        if os.path.exists(path):
            res = json.load(open(path, encoding="utf-8"))
        else:
            r = get(f"{BASE}/documents.json", date=day, type=2)
            res = (r.json().get("results") or []) if r is not None else []
            if k >= 3 and r is not None:   # 3日より前の一覧は変わらないので保存しておく
                json.dump(res, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        for d in res:
            if (d.get("docTypeCode") == "120" and d.get("ordinanceCode") == "010" and d.get("formCode") == "030000"
                    and d.get("withdrawalStatus") == "0" and d.get("csvFlag") == "1" and d.get("edinetCode")):
                old = found.get(d["edinetCode"])
                if old is None or (d.get("submitDateTime") or "") > (old.get("submitDateTime") or ""):
                    found[d["edinetCode"]] = d
        if k % 50 == 49:
            print(f"  {k + 1}日分（ここまでに{len(found)}社）")
    docs = list(found.values())
    print(f"有価証券報告書：{len(docs)}社")

    # 2. 各社の有報のCSV
    parsed, t0 = {}, time.time()
    for n, d in enumerate(docs, 1):
        path = f"{CACHE}/docs2/{d['docID']}.json"
        if os.path.exists(path):
            parsed[d["docID"]] = json.load(open(path, encoding="utf-8"))
        else:
            r = get(f"{BASE}/documents/{d['docID']}", type=5)
            p = {"majors": [], "holds": []}
            if r is not None and r.content[:2] == b"PK":
                try:
                    df = read_zip(r.content)
                    if df is not None:
                        p = parse(df)
                except Exception as e:
                    print("  読めなかった書類:", d["docID"], d.get("filerName"), e)
            json.dump(p, open(path, "w", encoding="utf-8"), ensure_ascii=False)
            parsed[d["docID"]] = p
        if n % 100 == 0:
            m = (time.time() - t0) / 60
            print(f"  {n}/{len(docs)}社（{m:.0f}分経過）")

    # 3. 東証の銘柄一覧（市場区分と業種）
    jpx = None
    import subprocess, sys
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "xlrd"], check=False)
    raw = None
    for local in ("data_j.xlsx", "data_j.xls"):   # 手で落としたファイルを左のファイル欄に置いた場合
        if os.path.exists(local):
            raw = open(local, "rb").read()
            break
    if raw is None:
        try:
            x = requests.get("https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xls", timeout=60,
                             headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                                      "Referer": "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"})
            raw = x.content
        except Exception as e:
            print("東証の銘柄一覧を取れませんでした:", e)
    if raw and raw[:4] in (b"\xd0\xcf\x11\xe0", b"PK\x03\x04"):
        jpx = pd.read_excel(io.BytesIO(raw), dtype=str, engine="xlrd" if raw[:2] != b"PK" else "openpyxl")
        print(f"東証の銘柄一覧：{len(jpx)}銘柄")
    else:
        print("東証の銘柄一覧を読めませんでした。https://www.jpx.co.jp/markets/statistics-equities/misc/01.html から"
              "「東証上場銘柄一覧」（data_j.xlsx）を落とし、Colabの左のファイル欄に入れてから、もう一度▶を押してください。")

    out = build(docs, parsed, jpx)
    with open("companies.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"できました：会社・団体 {len(out['nodes'])}、大株主の線 {len(out['sh'])}、政策保有の線 {len(out['cs'])}")
    try:
        from google.colab import files
        files.download("companies.json")
    except Exception:
        print("companies.json を保存しました")
