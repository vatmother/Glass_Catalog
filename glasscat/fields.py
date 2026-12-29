"""特性キーの定義と、メーカーごとの見出し → 共通キーの変換。

Excel版は「列番号」で特性を指定していたが、メーカーが列を増減すると壊れるため、
見出しの文字列から共通キーを決める。
"""
import re
import unicodedata

# (キー, 表示名)。ここにある順で軸の選択肢の先頭に並ぶ。
MAIN_FIELDS = [
    ("nd", "nd"),
    ("vd", "νd"),
    ("ne", "ne"),
    ("ve", "νe"),
    ("P_g_F", "θg-F"),
    ("dev_P_g_F", "Δθg-F"),
    ("density", "比重d"),
    ("lambda80", "着色度λ80 [nm]"),
    ("lambda70", "着色度λ70 [nm]"),
    ("lambda5", "着色度λ5 [nm]"),
    ("cte_-30_70", "線膨張係数 -30～70℃ [10-7/℃]"),
    ("cte_100_300", "線膨張係数 100～300℃ [10-7/℃]"),
    ("dndT_rel_HeNe_40_60", "dn/dT (He-Ne Line 40～60℃) relative [10-6/℃]"),
    ("dndT_rel_HeNe_20_40", "dn/dT (He-Ne Line 20～40℃) relative [10-6/℃]"),
    ("HK", "ヌープ硬さHK"),
    ("FA", "摩耗度FA"),
    ("Tg", "転移点Tg [℃]"),
    ("At", "屈伏点At/Ts [℃]"),
    ("E", "ヤング率E [GPa]"),
    ("G", "剛性率G [GPa]"),
    ("poisson", "ポアソン比"),
    ("k_thermal", "熱伝導率 [W/(m・K)]"),
    ("stress_opt", "光弾性定数β [10-12/Pa]"),
]
_LABELS = dict(MAIN_FIELDS)
_LABELS.update({
    "cp": "比熱Cp [J/(g・K)]", "strain_pt": "歪点 [℃]", "anneal_pt": "徐冷点 [℃]",
    "soften_pt": "軟化点 [℃]", "sigma_b": "曲げ強度σb [MPa]",
    "lam_tau80": "内部透過率 λτ80 [nm]", "lam_tau05": "内部透過率 λτ5 [nm]",
    "HK_rank": "ヌープ硬さ 級", "FA_beta": "β", "vd_1dp": "νd (小数1桁)", "vd_2dp": "νd (小数2桁)",
    "rel_price": "CDGM 価格係数 (H-K9L=10)",
    "schott_price": "SCHOTT 価格係数",
    "nF-nC": "nF-nC", "nF'-nC'": "nF'-nC'",
    "cci_B": "CCI B", "cci_G": "CCI G", "cci_R": "CCI R",
})
MAIN_KEYS = [k for k, _ in MAIN_FIELDS]

# 波長 [µm]（真空ではなく空気中の標準値。カタログの表記と同じ）
LINES = {
    "t": 1.01398, "s": 0.85211, "A'": 0.76819, "r": 0.70652, "C": 0.65627, "C'": 0.64385,
    "HeNe": 0.6328, "D": 0.58929, "d": 0.58756, "e": 0.54607, "F": 0.48613, "F'": 0.47999,
    "HeCd": 0.44157, "g": 0.435835, "h": 0.404656, "i": 0.365015,
}


def norm(text):
    """見出し比較用: 全半角統一・空白除去"""
    if text is None:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = s.replace("°C", "℃").replace("⊿", "Δ").replace("∆", "Δ").replace("’", "'").replace("′", "'").replace("～", "~").replace("〜", "~")
    return re.sub(r"\s+", "", s)


def name_key(name):
    """硝材名の同一判定用キー（"S-FSL 5" と "S-FSL5" を同一視）"""
    return norm(name).upper()


def label(key):
    if key in _LABELS:
        return _LABELS[key]
    m = re.match(r"dndT_(rel|abs)_(.+?)_(-?\d+)_(-?\d+)$", key)
    if m:
        return "dn/dT %s %s～%s℃ %s [10-6/℃]" % (
            m.group(2) + ("nm" if m.group(2).isdigit() else "線"), m.group(3), m.group(4), "relative" if m.group(1) == "rel" else "absolute")
    m = re.match(r"dv([de])dT_(rel|abs)_(-?\d+)_(-?\d+)$", key)
    if m:
        return "dν%s/dT %s～%s℃ %s [10-3/℃]" % (
            m.group(1), m.group(3), m.group(4), "relative" if m.group(2) == "rel" else "absolute")
    m = re.match(r"tau(\d+)_(\d+)$", key)
    if m:
        return "内部透過率 %smm厚 %snm" % m.groups()
    m = re.match(r"cte_(-?\d+)_(-?\d+)$", key)
    if m:
        return "線膨張係数 %s～%s℃ [10-7/℃]" % m.groups()
    m = re.match(r"(dev_)?(P'?)_(.+)_(.+)$", key)
    if m:
        return "%sθ%s%s-%s" % ("Δ" if m.group(1) else "", m.group(2)[1:], m.group(3), m.group(4))
    if key.startswith("n_"):
        return "n%s" % key[2:]
    return key


def _theta(s):
    m = re.match(r"^(Δ?)[θP]('?)([A-Za-z]'?)[_,]([A-Za-z]'?)$", s)
    if m:
        return "%sP%s_%s_%s" % ("dev_" if m.group(1) else "", m.group(2), m.group(3), m.group(4))
    return None


def _index(s):
    """屈折率の見出し (nd, nHe-Ne, n1529.6 ...)"""
    m = re.match(r"^n(He-Ne|He-Cd|[A-Za-z]'?|\d+(?:\.\d+)?)$", s)
    if not m:
        return None
    x = m.group(1).replace("-", "")
    if x in ("d", "e"):
        return "n" + x
    if x[0].isdigit():
        x = str(int(round(float(x))))
    return "n_" + x


_DIFF = re.compile(r"^n[A-Za-z]'?-n[A-Za-z]'?$")
_RANGE = re.compile(r"(-?\d+)\s*[/~]\s*\+?(-?\d+)")


def _rng(s):
    m = _RANGE.search(s)
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    if a == 20 and b == 0:  # OHARAカタログの誤記 "He-Ne(20~0)" = -20~0
        a = -20
    return "%d_%d" % (a, b)


_HOYA_LAST = {
    "DW": "chem_DW", "DA": "chem_DA", "Tblue": "chem_Tblue", "DNaOH": "chem_DNaOH", "DSTPP": "chem_DSTPP",
    "D0": "chem_D0", "DH": "chem_DH", "Tg": "Tg", "Ts": "At", "T1014.5": "strain_pt", "T1013": "anneal_pt",
    "T107.6": "soften_pt", "λ": "k_thermal", "Cp": "cp", "HK": "HK", "HKrank": "HK_rank", "FA": "FA",
    "E": "E", "G": "G", "μ": "poisson", "σb": "sigma_b", "B": "stress_opt", "d": "density",
    "λ80": "lambda80", "λ70": "lambda70", "λ5": "lambda5", "λτ80": "lam_tau80", "λτ5": "lam_tau05",
}


def hoya_key(heads):
    """HOYAの列見出し（上の行から順、結合セルは左詰めで補完済み） → キー"""
    h = [norm(x) for x in heads]
    top, sub, last = h[0], (h[1] if len(h) > 1 else ""), h[-1]
    allh = "|".join(h)
    nz = [x for x in h if x]
    if not nz:
        return None
    if "TemperatureCoefficientofRefractiveIndex" in top:
        m = re.search(r"Indexn(He-Ne|[A-Za-z]'?)(?=\d)", top)
        r = _rng("|".join(h[2:]))
        if m and r:
            return "dndT_%s_%s_%s" % ("abs" if "Absolute" in sub else "rel", m.group(1).replace("-", ""), r)
        m = re.search(r"\b(D0|D1|D2|E0|E1|λTk)\b", "|".join(h[2:]))
        return "td_" + m.group(1).replace("λTk", "Ltk") if m else None
    if "TemperatureCoefficientofAbbe" in top:
        r = _rng("|".join(h[2:]))
        return "dv%sdT_%s_%s" % ("e" if "dνe" in top else "d", "abs" if "Absolute" in sub else "rel", r) if r else None
    m = re.search(r"InternalTransmittance\((\d+)mm", allh)
    if m and last.isdigit():
        return "tau%s_%s" % (m.group(1), last)
    if "ThermalExpansion" in sub:
        r = _rng("|".join(h[2:]))
        return "cte_" + r if r else None
    if "DispersionFormula" in top:
        return "hoya_" + sub if re.match(r"^A\d(pow)?$", sub) else None
    if "CCI" in sub and last in ("B", "G", "R"):
        return "cci_" + last
    if "Chromaticity" in allh:
        return "chroma_" + last if last in ("x", "y") else None
    if "coolingvelocity" in top and last.startswith("β"):
        return "cool_" + last
    for s in (sub, top):
        if s in ("νd", "νe"):
            return "v" + s[1]
        k = _index(s) or _theta(s)
        if k:
            return k
        if _DIFF.match(s):
            return s
    return _HOYA_LAST.get(last)


_OHARA = {
    "λ80": "lambda80", "(λ70)": "lambda70", "λ70": "lambda70", "λ5": "lambda5",
    "λ0.80": "lam_tau80", "λ0.05": "lam_tau05",
    "StP(℃)": "strain_pt", "AP(℃)": "anneal_pt", "Tg(℃)": "Tg", "At(℃)": "At", "SP(℃)": "soften_pt",
    "FA": "FA", "Abrasion(Aa)": "FA", "Knoop(Hk)": "HK", "Group": "HK_rank", "Poisson's(σ)": "poisson",
    "Young's(E)": "E", "Rigidity(G)": "G", "β": "stress_opt", "RW(P)": "chem_RW", "RA(P)": "chem_RA",
    "W(S)max": "chem_WSmax", "W(S)min": "chem_WSmin", "SR": "chem_SR", "PR": "chem_PR",
    "D0": "td_D0", "D1": "td_D1", "D2": "td_D2", "E0": "td_E0", "E1": "td_E1", "λTK": "td_Ltk",
}


def ohara_key(heads):
    """OHARAの列見出し [グループ, 項目] → キー"""
    top, last = norm(heads[0]), norm(heads[-1])
    if not last:
        return None
    if last in ("νd", "νe"):
        return "v" + last[1]
    up = top.upper()
    if ("DN/DT" in up or "ΔN/ΔT" in up) and "CONSTANTS" not in up:  # 2025年版から "Δn/ΔT" 表記
        m = re.match(r"^(He-Ne|\d+|[A-Za-z]'?)\(", last)
        r = _rng(last)
        return "dndT_%s_%s_%s" % ("abs" if "abs" in top.lower() else "rel", m.group(1).replace("-", ""), r) if m and r else None
    if "INTERNALTRANSMISSION" in top.upper() and last.isdigit():
        return "tau10_" + last
    if "DISPERSIONFORMULA" in top.upper():
        return ("cauchy_" if "Cauchy" in top else "sell_") + last if re.match(r"^[AB]\d$", last) else None
    if top == "CCI" and last in ("B", "G", "R"):
        return "cci_" + last
    if "CTE" in top:
        r = _rng(last)
        return "cte_" + r if r else None
    if last.startswith(("k(W", "λ(W")):
        return "k_thermal"
    if last == "d" and "GRAVITY" in up:
        return "density"
    if last == "B":
        return None
    k = _OHARA.get(last) or _index(last) or _theta(last)
    if k:
        return k
    return last if _DIFF.match(last) else None


_CDGM = {
    "λTK(μm)": "td_Ltk", "Tg(℃)": "Tg", "Ts(℃)": "At", "T1014.5(℃)": "strain_pt", "T1013(℃)": "anneal_pt",
    "T107.6(℃)": "soften_pt", "λ[W/(m·K)]": "k_thermal", "cp[J/(g·K)]": "cp", "FA": "FA", "μ": "poisson",
    "λ80/λ5": "lambda80", "λ70/λ5": "lambda70", "RelativePrice": "rel_price",
}


def cdgm_key(heads):
    """CDGMの列見出し [1行目(結合補完済み), 2行目] → キー。λ80/λ5は呼び出し側で2つに分ける"""
    top, sub = norm(heads[0]).replace("μ", "μ").replace("・", "·"), norm(heads[1])
    m = re.match(r"^τ\((\d+)mm\)$", top)
    if m:
        return "tau%s_%s" % (m.group(1), sub) if sub.isdigit() else None
    m = re.match(r"^dn/dtrelative.*for([A-Za-z]'?)$", top)
    if m:
        r = _rng(sub)
        return "dndT_rel_%s_%s" % (m.group(1), r) if r else None
    m = re.match(r"^α(-?\d+)/(\d+)℃", top)
    if m:
        return "cte_%s_%s" % m.groups()
    m = re.match(r"^([KL])([123])$", top)
    if m:
        return "sell_%s%s" % ("A" if m.group(1) == "K" else "B", m.group(2))
    if re.match(r"^(A[0-5]|DW|DA|CR|RC\(S\)|RA\(S\))$", top):  # 等級・式の定義が他社と異なるため別キー
        return "cdgm_" + top
    if re.match(r"^(D[012]|E[01])$", top):
        return "td_" + top
    for head, k in (("HK(", "HK"), ("E(", "E"), ("G(", "G"), ("B(", "stress_opt"), ("ρ(", "density")):
        if top.startswith(head):
            return k
    if top in ("νd", "νe"):
        return "v" + top[1]
    return _CDGM.get(top) or _index(top) or _theta(top) or (top if _DIFF.match(top) else None)


_SCHOTT = {
    "K": "stress_opt", "Density": "density", "Tg": "Tg", "T13": "anneal_pt", "T7.6": "soften_pt", "AT": "At",
    "alpha-30/70": "cte_-30_70", "alpha20/300": "cte_20_300", "AbrasionHG-J": "FA", "rel.Price": "schott_price",
    "WR-J": "chem_RW", "SR-J": "chem_RA", "lambda": "td_Ltk", "Colourcode": "colour",
}


def schott_key(top, head):
    """SCHOTTの列見出し [グループ(結合補完済み), 項目] → キー"""
    t, s = norm(top), norm(head)
    m = re.match(r"^TAUI(\d+)/(\d+)$", s)
    if m:
        return "tau%s_%s" % m.groups()
    if "temperaturecoefficients" in t:
        m, r = re.match(r"^(\d+(?=nm)|[a-z](?=-line))", s), _rng(t)
        if m and r:
            return "dndT_%s_%s_%s" % ("abs" if t.startswith("Abs") else "rel", m.group(1), r)
    if t.startswith("Constantsfordn/dT") and s in ("D0", "D1", "D2", "E0", "E1", "lambda"):
        return "td_" + s.replace("lambda", "Ltk")
    m = re.match(r"^([BC])([123])$", s)
    if m:
        return "sell_%s%s" % ("A" if m.group(1) == "B" else "B", m.group(2))
    if s in ("CR", "FR", "SR", "AR", "PR"):
        return "schott_" + s
    for head_, k in (("Young", "E"), ("Poisson", "poisson"), ("Knoop", "HK"), ("Heatcapacity", "cp"), ("Heatconductivity", "k_thermal")):
        if s.startswith(head_):
            return k
    if s in ("vd", "ve"):
        return s
    if s == "n632.8":
        return "n_HeNe"
    return _SCHOTT.get(s) or _index(s) or _theta(re.sub("^DP", "ΔP", s)) or (s if _DIFF.match(s) else None)


_SUMITA = {
    "vd": "vd", "ve": "ve", "HK": "HK", "HKL": "HK_rank", "HV": "sumita_HV", "Ha": "FA", "E": "E", "G": "G", "PO": "poisson",
    "Tg": "Tg", "At": "At", "Th": "k_thermal", "Cp": "cp", "RW": "chem_RW", "RA": "chem_RA", "DW": "sumita_DW",
    "C80": "lambda80", "(C70)": "lambda70", "C05": "lambda5", "SG": "density", "DgF": "dev_P_g_F", "lambdaTK": "td_Ltk",
}


def sumita_key(head):
    """SUMITAの列見出し → キー。線膨張係数と透過率は、範囲や厚みが別の列にあるので呼び出し側で扱う"""
    s = norm(head)
    m = re.match(r"^(rel|abs)([+-]?\d+)/([+-]?\d+)_(\d+|[a-z])", s)
    if m:
        return "dndT_%s_%s_%d_%d" % (m.group(1), m.group(4), int(m.group(2)), int(m.group(3)))
    m = re.match(r"^([tsrACdeFghi])('?)([tsrACdeFghi])('?)$", s)
    if m and s not in _SUMITA:
        a, b = m.group(1) + m.group(2), m.group(3) + m.group(4)
        prime = "'" if "'" in s else ""  # C't, eC', F'e, iF' は nF'-nC' を分母とする比
        return "P%s_%s_%s" % (prime, a, b)
    if re.match(r"^A[0-5]$", s):
        return "sumita_" + s
    if re.match(r"^(D[012]|E[01])$", s):
        return "td_" + s
    return _SUMITA.get(s) or _index(s) or (s if _DIFF.match(s) else None)


# 汎用CSV/Excel用の見出し別名
ALIASES = {
    "硝材名": "name", "硝材": "name", "glass": "name", "name": "name", "glasstype": "name", "glassname": "name",
    "メーカー": "maker", "maker": "maker", "model": "maker", "manufacturer": "maker", "vendor": "maker",
    "低tg材": "low_tg", "低tg材判定": "low_tg", "lowtg": "low_tg", "備考": "note", "note": "note",
    "abbe": "vd", "vd": "vd", "νd": "vd", "nd": "nd", "θgf": "P_g_F", "θg-f": "P_g_F", "θg,f": "P_g_F", "pgf": "P_g_F",
    "d": "density", "比重": "density", "比重d": "density", "density": "density",
    "λ80": "lambda80", "λ70": "lambda70", "λ5": "lambda5", "着色度λ80": "lambda80", "着色度λ70": "lambda70",
    "線膨張係数": "cte_-30_70", "cte": "cte_-30_70", "α": "cte_-30_70", "dn/dt": "dndT_rel_HeNe_40_60", "hk": "HK", "fa": "FA",
    "ヌープ硬さhk": "HK", "ヌープ硬さ": "HK", "摩耗度fa": "FA", "摩耗度": "FA", "tg": "Tg", "ts": "At", "at": "At",
    "ヤング率": "E", "剛性率": "G", "ポアソン比": "poisson",
}


def generic_key(head):
    """汎用表の見出し → キー。キー名そのもの・表示名・別名を受け付ける"""
    s = norm(head)
    if not s:
        return None
    low = s.lower()
    if low in ALIASES:
        return ALIASES[low]
    for k, lb in _LABELS.items():
        if s == norm(k) or s == norm(lb):
            return k
    if re.match(r"^(dndT_(rel|abs)_.+_-?\d+_-?\d+|tau\d+_\d+|cte_-?\d+_-?\d+|(dev_)?P'?_.+_.+|n_.+|td_\w+)$", s):
        return s
    return _index(s) or _theta(s)


def ordered_keys(keys):
    """軸の選択肢の並び: 主要特性 → その他"""
    keys = set(keys)
    return [k for k in MAIN_KEYS if k in keys] + sorted(k for k in keys if k not in _LABELS or k not in MAIN_KEYS)
