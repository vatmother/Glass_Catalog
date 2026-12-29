"""カタログファイルの読み込み（HOYA公式Excel / OHARA公式Excel / Zemax AGF / 汎用CSV・Excel）"""
import csv
import os
import re
import warnings
import zipfile

from . import dispersion
from .db import Glass, ohara_series
from .fields import cdgm_key, generic_key, hoya_key, name_key, norm, ohara_key, schott_key, sumita_key

MAKERS = ["HOYA", "OHARA", "HIKARI", "SUMITA", "SCHOTT", "CDGM", "その他"]


class ImportResult(object):
    def __init__(self):
        self.glasses, self.messages = [], []


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def guess_maker(text):
    u = str(text).upper()
    for m in MAKERS[:-1]:
        if m in u:
            return m
    if "NIKON" in u:
        return "HIKARI"
    return None


def maker_from_name(name):
    n = name_key(name)
    if n.startswith(("J-", "Q-")):
        return "HIKARI"
    if n.startswith("K-"):
        return "SUMITA"
    if n.startswith(("S-", "L-")):
        return "OHARA"
    if n.startswith(("H-", "D-")):
        return "CDGM"
    if n.startswith("N-"):
        return "SCHOTT"
    return None


# ---------------------------------------------------------------- Excel
def read_sheets(path):
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            ws.reset_dimensions() if hasattr(ws, "reset_dimensions") else None
            out.append((ws.title, [list(r) for r in ws.iter_rows(values_only=True)]))
        wb.close()
    return out


def _find(rows, words, nrow=12):
    for i, r in enumerate(rows[:nrow]):
        for j, v in enumerate(r):
            if isinstance(v, str) and norm(v).lower() in words:
                return i, j
    return None


def _cell(r, j):
    return r[j] if j < len(r) else None


def _fill(rows, idx, ncol):
    """見出しの結合セルを右方向に補完。上位の見出しが変わったら下位の補完は打ち切る"""
    out = []
    for lv, i in enumerate(idx):
        cur, line = None, []
        for j in range(ncol):
            v = _cell(rows[i], j)
            if v is not None and norm(v):
                cur = v
            elif any(_cell(rows[u], j) is not None and norm(_cell(rows[u], j)) for u in idx[:lv]):
                cur = None
            line.append(cur)
        out.append(line)
    return out


def parse_hoya(rows, res):
    pos = _find(rows, ("glasstype",))
    if not pos or not any("DispersionFormula" in norm(v) for r in rows[:12] for v in r if isinstance(v, str)):
        return False
    r0, cn = pos
    ncol = max(len(r) for r in rows[:r0 + 6])
    first = next((i for i in range(r0 + 1, len(rows)) if _cell(rows[i], cn) and any(
        _num(v) is not None and 1.3 < _num(v) < 2.5 for v in rows[i][cn + 1:cn + 8])), None)
    if first is None:
        return False
    idx = list(range(r0, first))
    filled = _fill(rows, idx[:2], ncol)  # 上2段だけ結合補完し、下段はその列の値をそのまま使う
    keys, unknown, xr, cclass = {}, 0, {}, None
    for j in range(ncol):
        heads = [f[j] for f in filled] + [_cell(rows[i], j) for i in idx[2:]]
        if j < cn and "classification" in norm(_cell(rows[r0], j)).lower():
            cclass = j
        if j <= cn:
            continue
        if "CrossReference" in norm(heads[0]):
            m = guess_maker(heads[1] or "")
            if m and norm(heads[-1]).lower() == "glasstype":
                xr[j] = m
            continue
        k = hoya_key(heads)
        if k:
            keys[j] = k
        elif any(_num(_cell(r, j)) is not None for r in rows[first:]):
            unknown += 1
    n = 0
    for r in rows[first:]:
        name = _cell(r, cn)
        if not name or not str(name).strip():
            continue
        props = {}
        for j, k in keys.items():
            v = _num(_cell(r, j))
            if v is not None:
                props.setdefault(k, v)
        if "nd" not in props:
            continue
        cls = norm(_cell(r, cclass)) if cclass is not None else ""
        xref = {m: str(_cell(r, j)).strip() for j, m in xr.items() if _cell(r, j) and str(_cell(r, j)).strip()}
        res.glasses.append(Glass("HOYA", name, props, status=cls, xref=xref))
        n += 1
    res.messages.append("HOYA形式: %d硝材、%d特性を認識（未対応の数値列 %d）" % (n, len(set(keys.values())), unknown))
    return True


def parse_ohara(rows, res):
    pos = _find(rows, ("glass", "glasstype"))
    if not pos or not any("REFRACTIVEINDICES" in norm(v).upper() for r in rows[:12] for v in r if isinstance(v, str)):
        return False
    r0, cn = pos
    ncol = max(len(r) for r in rows[:r0 + 2])
    top = _fill(rows, [r0 - 1], ncol)[0] if r0 else [None] * ncol
    keys, unknown = {}, 0
    for j in range(cn + 1, ncol):
        k = ohara_key([top[j], _cell(rows[r0], j)])
        if k:
            keys[j] = k
        elif norm(_cell(rows[r0], j)) not in ("Code(d)", "Code(e)", "") and any(
                _num(_cell(r, j)) is not None for r in rows[r0 + 1:]):
            unknown += 1
    # ヤング率・剛性率は、旧版が10^8N/m2、2025年版以降がGPa。値の大きさで見分ける
    es = sorted(v for v in (_num(_cell(r, j)) for j, k in keys.items() if k == "E" for r in rows[r0 + 1:]) if v)
    scale = 10.0 if es and es[len(es) // 2] > 300 else 1.0
    vdcols = [j for j, k in sorted(keys.items()) if k == "vd"]
    n = 0
    for r in rows[r0 + 1:]:
        name = _cell(r, cn)
        if not name or not str(name).strip():
            continue
        props = {}
        for j, k in keys.items():
            v = _num(_cell(r, j))
            if v is not None:
                props.setdefault(k, v / scale if k in ("E", "G") else v)
        if "nd" not in props:
            continue
        ser = ohara_series(name)
        if len(vdcols) == 2:  # νdは小数1桁と2桁の2列ある。採用列はExcel版と同じ（S:2桁, L:1桁）
            one, two = _num(_cell(r, vdcols[0])), _num(_cell(r, vdcols[1]))
            if one is not None:
                props["vd_1dp"] = one
            if two is not None:
                props["vd_2dp"] = two
            pick = one if ser == "L" else two
            if pick is not None:
                props["vd"] = pick
        est = dispersion.dndt_hene(props)
        props.update(est)
        res.glasses.append(Glass("OHARA", name, props, series=ser, calc=est))
        n += 1
    res.messages.append("OHARA形式: %d硝材、%d特性を認識（未対応の数値列 %d）" % (n, len(set(keys.values())), unknown))
    return True


def parse_cdgm(rows, res):
    """CDGM公式Excel（1行目が特性名、2行目が波長や温度範囲）"""
    pos = _find(rows, ("glass",), 3)
    if not pos:
        return False
    r0, cn = pos
    heads = [norm(v) for v in rows[r0]]
    if "K1" not in heads or "λ80/λ5" not in heads or len(rows) < r0 + 3:
        return False
    ncol = max(len(r) for r in rows[r0:r0 + 2])
    top, keys, unknown = _fill(rows, [r0], ncol)[0], {}, 0
    for j in range(cn + 1, ncol):
        # 2行目が空の列では、結合セルの補完を使わない（空白の区切り列に左の見出しが及ぶため）
        k = cdgm_key([top[j] if norm(_cell(rows[r0 + 1], j)) else _cell(rows[r0], j), _cell(rows[r0 + 1], j)])
        if k:
            keys[j] = k
        elif norm(_cell(rows[r0], j)) != "Code" and any(_num(_cell(r, j)) is not None for r in rows[r0 + 2:]):
            unknown += 1
    n = 0
    for r in rows[r0 + 2:]:
        name = _cell(r, cn)
        if not name or not str(name).strip():
            continue
        props = {}
        for j, k in keys.items():
            v = _cell(r, j)
            if k in ("lambda80", "lambda70"):  # "340/290" や "325/-" の形
                a, _, b = str(v or "").partition("/")
                if _num(a) is not None:
                    props[k] = _num(a)
                    if _num(b) is not None:
                        props["lambda5"] = _num(b)
                continue
            v = _num(v)
            if v is not None:
                props.setdefault(k, v / 100.0 if k in ("E", "G") else v)  # 10^7Pa → GPa
        if "nd" not in props:
            continue
        est = dispersion.dndt_hene(props)
        props.update(est)
        # このExcelには廃止の区別が無いので、分類はNone（既存の分類を保つ）にする
        res.glasses.append(Glass("CDGM", name, props, calc=est, status=None))
        n += 1
    res.messages.append("CDGM形式: %d硝材、%d特性を認識（未対応の数値列 %d）" % (n, len(set(keys.values())), unknown))
    return True


def parse_schott(rows, res):
    """SCHOTT公式Excel（Preferred / Inquiry glasses の各シート）"""
    pos = _find(rows, ("glass",), 8)
    if not pos or pos[0] == 0 or "Colourcode" not in [norm(v) for v in rows[pos[0]]]:
        return False
    r0, cn = pos
    ncol = len(rows[r0])
    top, keys, unknown = _fill(rows, [r0 - 1], ncol)[0], {}, 0
    for j in range(cn + 1, ncol):
        k = schott_key(top[j], rows[r0][j])
        if k:
            keys[j] = k
    status = "Inquiry" if any("Inquiryglasses" in norm(v) for v in rows[0]) else ""
    n = 0
    for r in rows[r0 + 1:]:
        name, props = _cell(r, cn), {}
        for j, k in keys.items():
            if k == "colour":  # "42/36" = λ80/λ5 を10nm単位で表示。"*" 付きはλ70/λ5
                m = re.match(r"^(\d+)/(\d*)-*(\*?)", norm(_cell(r, j)))
                if m:
                    props["lambda70" if m.group(3) else "lambda80"] = float(m.group(1)) * 10
                    if m.group(2):
                        props["lambda5"] = float(m.group(2)) * 10
                continue
            v = _num(_cell(r, j))
            if v is not None:
                props.setdefault(k, round(v * 10, 6) if k.startswith("cte_") else v)  # 10^-6/K → 10^-7/K
        if not name or "nd" not in props:
            continue
        est = dispersion.dndt_from_constants(props)
        props.update(est)
        res.glasses.append(Glass("SCHOTT", re.sub(r"\s+", " ", str(name)), props, calc=est, status=status))
        n += 1
    res.messages.append("SCHOTT形式%s: %d硝材、%d特性を認識" % ("（受注品 Inquiry）" if status else "", n, len(set(keys.values()))))
    return True


def parse_sumita(rows, res):
    """SUMITA公式Excel"""
    pos = _find(rows, ("gtype",), 6)
    if not pos or "DgF" not in [norm(v) for v in rows[pos[0]]]:
        return False
    r0, cc = pos
    cn = cc + 1  # GTYPEは「コード・硝材名」の2列分の見出し
    heads = [norm(v) for v in rows[r0]]
    keys = {j: sumita_key(h) for j, h in enumerate(heads) if j > cn and h}
    at = {h: j for j, h in enumerate(heads) if h}
    n = 0
    for r in rows[r0 + 1:]:
        name, props = _cell(r, cn), {}
        for j, k in keys.items():
            v = _num(_cell(r, j))
            if v is None:
                continue
            m = re.match(r"^(T[12])_(\d+)$", heads[j])
            if m:
                t = _num(_cell(r, at.get(m.group(1) + "_thick", len(r))))
                if t:
                    props["tau%g_%s" % (t, m.group(2))] = v
            elif k:  # 着色度は10nm単位、E・Gは10^8N/m2、比熱はJ/(kg・K)
                props.setdefault(k, v * 10 if k.startswith("lambda") else v / 10.0 if k in ("E", "G") else v / 1000.0 if k == "cp" else v)
        for a, b in (("Low-Range", "a-Low"), ("High-Range", "a-High")):
            m = re.match(r"^([+-]?\d+)/([+-]?\d+)$", norm(_cell(r, at[a]))) if a in at and b in at else None
            v = _num(_cell(r, at[b])) if m else None
            if v is not None:
                props["cte_%d_%d" % (int(m.group(1)), int(m.group(2)))] = v
        if not name or "nd" not in props:
            continue
        est = dispersion.dndt_from_constants(props)
        props.update(est)
        low = "PrecisionMolding" in norm(_cell(r, at["Memo"])) if "Memo" in at else None
        res.glasses.append(Glass("SUMITA", name, props, calc=est, low_tg=low))
        n += 1
    res.messages.append("SUMITA形式: %d硝材、%d特性を認識" % (n, len({k for g in res.glasses for k in g.props})))
    return True


TRUE_WORDS = ("yes", "1", "1.0", "true", "○", "はい", "y")


def parse_generic(rows, res, maker=None, source="catalog", title=""):
    """1行目付近に見出しがある一般的な表"""
    for i, r in enumerate(rows[:12]):
        keys = {j: generic_key(v) for j, v in enumerate(r) if isinstance(v, str)}
        keys = {j: k for j, k in keys.items() if k}
        if "name" in keys.values() and len(set(keys.values()) - {"name", "maker", "note", "low_tg"}) >= 1:
            break
    else:
        return False
    ignored = [str(v) for j, v in enumerate(r) if v is not None and norm(v) and j not in keys]
    n, unknown = 0, []
    for row in rows[i + 1:]:
        meta, props = {}, {}
        for j, k in keys.items():
            v = _cell(row, j)
            if k in ("name", "maker", "note", "low_tg"):
                if v is not None and str(v).strip():
                    meta.setdefault(k, str(v).strip())
            elif _num(v) is not None:
                props.setdefault(k, _num(v))
        if not meta.get("name") or not props:
            continue
        mk = guess_maker(meta["maker"]) if meta.get("maker") else maker
        if mk is None and meta.get("maker") in (None, "その他"):
            mk = maker_from_name(meta["name"])
        if mk is None:
            mk = meta.get("maker") or "その他"
        low = meta.get("low_tg")
        g = Glass(mk, meta["name"], props, source=source, note=meta.get("note", ""),
                  low_tg=None if low is None else low.lower() in TRUE_WORDS)
        g.series = ohara_series(g.name) if mk == "OHARA" else ""
        if mk == "その他":
            unknown.append(g.name)
        res.glasses.append(g)
        n += 1
    res.messages.append("汎用表%s: %d硝材" % ("「%s」" % title if title else "", n) + (
        "（読み飛ばした列: %s）" % ", ".join(ignored) if ignored else ""))
    if unknown:
        res.messages.append("メーカー不明のため「その他」: %s" % ", ".join(unknown[:10]))
    return True


def load_excel(path, maker=None, source="catalog"):
    res = ImportResult()
    base_maker = maker or guess_maker(os.path.basename(path))
    generic = []
    for title, rows in read_sheets(path):
        if not rows:
            continue
        # OHARAの判定は見出しの「Refractive Indices」だけなので、同じ語を使うSCHOTTを先に見る
        if not any(f(rows, res) for f in (parse_schott, parse_sumita, parse_cdgm, parse_hoya, parse_ohara)):
            generic.append((title, rows))
    if not res.glasses:  # 公式形式が無いときだけ汎用表として読む
        for title, rows in generic:
            parse_generic(rows, res, base_maker, source, title)
    return res


def load_csv(path, maker=None, source="catalog"):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("文字コードを判別できません（UTF-8 か Shift_JIS にしてください）")
    delim = "\t" if text.count("\t") > text.count(",") else ","
    res = ImportResult()
    rows = [[c if c != "" else None for c in r] for r in csv.reader(text.splitlines(), delimiter=delim)]
    if not (parse_hoya(rows, res) or parse_ohara(rows, res)):
        parse_generic(rows, res, maker or guess_maker(os.path.basename(path)), source)
    return res


# ---------------------------------------------------------------- AGF
_AGF_STATUS = {2: "廃止", 3: "Special", 4: "Melt"}


def parse_agf(text, maker, res):
    recs, cur, tag = [], None, None
    for line in text.splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "NM" and len(p) >= 6:
            cur = {"NM": p[1:], "IT": []}
            recs.append(cur)
            tag = None
        elif cur is not None and p[0] == "IT":
            v = [_num(x) for x in p[1:]]
            if len(v) >= 2 and None not in v:
                cur["IT"].append(v)
        elif cur is not None and p[0] in ("ED", "CD", "TD", "GC", "LD"):
            cur[p[0]], tag = p[1:], p[0]
        elif cur is not None and tag and _num(p[0]) is not None:  # HIKARIは長い係数の行を折り返している
            cur[tag] = cur[tag] + p
        else:
            tag = None
    bad, infrared, badtd = [], [], []
    variants = [r for r in recs if maker == "SUMITA" and re.search(r"\([MS]\)$", r["NM"][0], re.I)]
    if variants:
        res.messages.append("末尾が (M)・(S) の派生データ %d件は除外" % len(variants))
        recs = [r for r in recs if r not in variants]
    for r in recs:
        nm = r["NM"]
        ld = _num((r.get("LD") or [None])[0])
        if ld and ld > 0.5876:  # d線を透過しない赤外硝材。ndは名目値なのでマップに載せない
            infrared.append(nm[0])
            continue
        nd, vd = _num(nm[3]), _num(nm[4])
        props = {"nd": nd, "vd": vd}
        calc = set()
        formula = int(_num(nm[1]) or 0)
        coef = [_num(x) or 0.0 for x in r.get("CD", [])]
        cons = None
        try:
            cons = dispersion.constants(formula, coef)
        except (ValueError, ZeroDivisionError, OverflowError):
            pass
        # 分散式の解釈が正しいことをカタログのndで確認できた場合だけ計算値を使う
        if cons and nd and abs(cons["nd"] - nd) < 1e-4:
            for k, v in cons.items():
                if k not in props:
                    props[k] = v
                    calc.add(k)
        else:
            cons = None
            bad.append(nm[0])
        ed = [_num(x) for x in r.get("ED", [])]
        for k, i, scale in (("cte_-30_70", 0, 10), ("cte_100_300", 1, 10), ("density", 2, 1)):
            if len(ed) > i and ed[i]:
                props[k] = round(ed[i] * scale, 6)
        if cons:
            def n_of(lam):
                return dispersion.index(formula, coef, lam)
            tau = {}
            for it in r["IT"]:
                t = it[2] if len(it) > 2 and it[2] else 10.0
                if it[1] > 0:
                    tau[round(it[0] * 1000)] = it[1] ** (10.0 / t)
            for l, t in tau.items():
                props["tau10_%d" % l] = round(t, 4)
                calc.add("tau10_%d" % l)
            try:
                est = dispersion.coloration(tau, n_of, nd) if tau else {}
            except (ValueError, ZeroDivisionError):
                est = {}
            td = [_num(x) for x in r.get("TD", [])]
            if td and td[0] is not None and abs(td[0]) > 1e-3:  # 本来は1e-5程度。HIKARIの2019年版に指数の抜けた誤記がある
                badtd.append(nm[0])
            elif len(td) >= 6 and None not in td and any(td[:5]):
                nh = cons["n_HeNe"]
                for a, b in ((20, 40), (40, 60)):
                    est["dndT_rel_HeNe_%d_%d" % (a, b)] = round(dispersion.dndt_rel(td, nh, 0.6328, a, b), 1)
            props.update(est)
            calc.update(est)
        st = int(_num(nm[6]) or 0) if len(nm) > 6 else 0
        g = Glass(maker, nm[0], {k: v for k, v in props.items() if v is not None}, calc=calc,
                  status=_AGF_STATUS.get(st, ""))
        g.series = ohara_series(g.name) if maker == "OHARA" else ""
        res.glasses.append(g)
    res.messages.append("AGF形式: %d硝材（θgF・着色度・dn/dTは分散式などからの計算値）" % (len(recs) - len(infrared)))
    if infrared:
        res.messages.append("可視域を透過しない赤外硝材のため除外: %s" % ", ".join(infrared))
    if badtd:
        res.messages.append("温度係数の値が異常（ファイルの誤記）なためdn/dTを省いた硝材: %s" % ", ".join(badtd))
    if bad:
        res.messages.append("分散式からndを再現できず計算値を省いた硝材: %s" % ", ".join(bad[:10]))
    return bool(recs)


def _agf_text(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def load_agf(path, maker=None):
    res = ImportResult()
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            files = [i for i in z.infolist() if i.filename.lower().endswith(".agf")]
            if not files:
                raise ValueError("ZIPの中にAGFファイルがありません")
            if any(i.file_size > 50000000 for i in files):
                raise ValueError("ZIP内のファイルが大きすぎます")
            items = [(i.filename, z.read(i)) for i in files]
    else:
        items = [(os.path.basename(path), open(path, "rb").read())]
    for fn, raw in items:
        mk = maker or guess_maker(fn) or guess_maker(os.path.basename(path))
        if mk is None:
            raise ValueError("メーカーを判別できません。取り込み画面でメーカーを指定してください")
        parse_agf(_agf_text(raw), mk, res)
    return res


def load(path, maker=None, source="catalog"):
    """拡張子と中身から形式を判別して読み込む"""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".agf", ".zip"):
        res = load_agf(path, maker)
    elif ext in (".xlsx", ".xlsm"):
        res = load_excel(path, maker, source)
    elif ext in (".csv", ".txt", ".tsv"):
        res = load_csv(path, maker, source)
    else:
        raise ValueError("未対応の形式です: %s（xlsx / xlsm / csv / agf / zip）" % ext)
    for g in res.glasses:
        g.source = source
        g.origin = os.path.basename(path)
    if not res.glasses:
        raise ValueError("硝材データを見つけられませんでした。見出し行に硝材名と特性名があるか確認してください")
    return res
