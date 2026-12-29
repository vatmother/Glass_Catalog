"""実行: python -m pytest tests -q"""
import csv
import glob
import os
import re
import shutil
import statistics
import sys
import zipfile

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import glasscat  # noqa: E402,F401
from glasscat import dispersion, importers, lines, migrate, presets, search  # noqa: E402
from glasscat.db import Database, Glass, hidden_by_rule, name_key  # noqa: E402

XLSM = glob.glob(os.path.join(ROOT, "*.xlsm"))[0]


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("db") / "g.db")
    migrate.migrate(XLSM, p)
    db = Database(p)
    yield db, db.all(), dict(db.get_setting("presets_excel"))
    db.close()


def chart_points(no):
    xml = zipfile.ZipFile(XLSM).read("xl/charts/chart%d.xml" % no).decode("utf-8")
    out = {}
    for s in re.findall(r"<c:ser>.*?</c:ser>", xml, re.S):
        nm = re.search(r"<c:tx><c:v>(.*?)</c:v>", s)
        if not nm:
            continue
        x, y = [float(re.search(r"<c:%s>.*?<c:v>(.*?)</c:v>" % t, s, re.S).group(1)) for t in ("xVal", "yVal")]
        mk = re.search(r"<c:marker>.*?</c:marker>", s, re.S).group(0)
        col = re.findall(r'srgbClr val="(\w+)"', mk)
        out[name_key(nm.group(1))] = (x, y, "#" + col[0] if col else None, 'size val="7"' in mk)
    return out


# チャート保存後にカタログ値と食い違っている点（元ブック側の不一致）
KNOWN = {("θgF-vd(着色度)", "FCD600"), ("θgF-vd(着色度)", "FCD500"), ("nd-vd(着色度)", "M-FCD500")}


# 追加済み表の値と、保存されたマーカー色が矛盾している点（元ブック側の色が古い）
STALE_COLOR = {(s, g) for s in ("dndT", "HK-FA(着色度)", "線膨張係数(着色度)") for g in ("NBFD29", "NBFD32", "M-PCD55AR")}


@pytest.mark.parametrize("sheet", sorted(migrate.CHARTS))
def test_chart_matches_excel(data, sheet):
    db, glasses, ps = data
    p = ps[sheet]
    hidden = hidden_by_rule(glasses)
    mine = {name_key(g.name): g for g in presets.visible(glasses, p, hidden)}
    # 全硝材（表示判定によらず）から座標・色を照合
    every = {name_key(g.name): g for g in glasses}
    n = 0
    for k, (x, y, col, big) in chart_points(migrate.CHARTS[sheet]).items():
        if (sheet, k) in KNOWN:
            continue
        g = every[k]
        gx, gy = presets.axis_value(p, "x", g.props), presets.axis_value(p, "y", g.props)
        if gx is None:  # Excelはデータ無しを0としてプロットしていた
            assert x == 0
            continue
        assert gx == pytest.approx(x, abs=1e-6) and gy == pytest.approx(y, abs=1e-6), k
        assert g.low_tg == big, k
        c = presets.color_of(p, g.props)
        if c is not None and col is not None and (sheet, k) not in STALE_COLOR:
            assert c == col, k
        n += 1
    assert n > 200
    if p["override"]:  # 手動整理済みチャート: 表示対象も一致すること
        chart = set(chart_points(migrate.CHARTS[sheet]))
        later = {name_key(g.name) for g in glasses if "260911" in g.note}
        diff = (chart - set(mine)) | (set(mine) - chart - later)
        rest = diff - {"S-PHM52Q", "TAFD35", "TAC6", "M-TAFD315", "S-LAL12Q", "FCD600"}
        # 残りは、カタログに無くExcelのチャートだけにある硝材1件まで
        assert len(rest) <= 1 and all("Excelのチャートから移行" in every[k].note for k in rest), diff


def test_visible_rule_matches_excel_flags(data):
    """「表示する行」列の計算済み値と、ルールの結果が一致する（カタログ記載分）"""
    db, glasses, _ = data
    sheets = dict(importers.read_sheets(XLSM))
    shown = {name_key(r[2]) for s in ("OHARA S", "OHARA L") for r in sheets[s][3:] if len(r) > 2 and r[2] and r[0]}
    shown |= {name_key(r[5]) for r in sheets["HOYA"][5:] if len(r) > 5 and r[5] and r[2]}
    cat = [g for g in glasses if "から移行" not in g.note]
    hidden = hidden_by_rule(cat)
    assert {name_key(g.name) for g in cat if g.id not in hidden} == shown
    assert len(shown) == 209


def test_dispersion_against_catalog(data):
    n = 0
    for g in data[1]:
        if "sell_A1" in g.props:
            c = [g.props["sell_%s%d" % (a, i)] for i in (1, 2, 3) for a in "AB"]
            r = dispersion.constants(2, c)
            assert abs(r["nd"] - g.props["nd"]) < 2e-5, g.name
            assert abs(r["vd"] - g.props["vd_2dp"]) < 0.03, g.name
            assert abs(r["P_g_F"] - g.props["P_g_F"]) < 6e-4, g.name
            n += 1
    assert n == 155


def estimate_errors(glasses):
    l80, dn = [], []
    for g in glasses:
        if "sell_A1" not in g.props:
            continue
        c = [g.props["sell_%s%d" % (a, i)] for i in (1, 2, 3) for a in "AB"]
        tau = {int(k[6:]): v for k, v in g.props.items() if k.startswith("tau10_")}
        est = dispersion.coloration(tau, lambda l: dispersion.index(2, c, l), g.props["nd"])
        for k, v in est.items():
            if k in g.props:
                l80.append(v - g.props[k])
        td = [g.props.get("td_" + k) for k in ("D0", "D1", "D2", "E0", "E1", "Ltk")]
        if None not in td and "dndT_rel_HeNe_40_60" in g.props:
            dn.append(dispersion.dndt_rel(td, g.props["n_HeNe"], .6328, 40, 60) - g.props["dndT_rel_HeNe_40_60"])
    return l80, dn


def test_estimates(data):
    l80, dn = estimate_errors(data[1])
    print("着色度 n=%d 平均%.1f 最大|%.1f|nm / dn/dT n=%d 平均%.2f 最大|%.2f|" % (
        len(l80), statistics.mean(l80), max(map(abs, l80)), len(dn), statistics.mean(dn), max(map(abs, dn))))
    assert len(l80) > 130 and sorted(map(abs, l80))[int(len(l80) * .9)] <= 7
    assert len(dn) > 100 and sorted(map(abs, dn))[int(len(dn) * .95)] <= 0.15


AGF = """CC TEST
NM S-NEW1 2 516641 1.516330 64.06 0 0 1
ED 5.8 7.1 2.38 0 0
CD 9.17473918E-01 5.27701411E-03 3.52687665E-01 1.70809497E-02 1.05579788E+00 1.04302583E+02 0 0 0 0
TD 6.37E-06 1.48E-08 -4.17E-11 4.37E-07 7.14E-10 0.147 25
IT 0.310 0.40 10
IT 0.320 0.71 10
IT 0.330 0.87 10
IT 0.340 0.942 10
NM S-FPL51 2 497816 1.497000 81.54 0 2 1
CD 1.17010505 0.00616203924 0.0475710783 0.0263372876 0.763832445 141.882642
"""


def test_agf_import_and_update(data, tmp_path):
    f = tmp_path / "OHARA_test.agf"
    f.write_text(AGF)
    r = importers.load(str(f))
    a, b = r.glasses
    assert (a.maker, a.series) == ("OHARA", "S")
    assert a.props["cte_-30_70"] == 58 and a.props["density"] == 2.38
    assert abs(a.props["P_g_F"] - 0.5333) < 5e-4 and "P_g_F" in a.calc
    assert abs(a.props["dndT_rel_HeNe_40_60"] - 4.7) <= 0.3
    assert 320 < a.props["lambda80"] < 335
    db = Database(str(tmp_path / "t.db"))
    db.save(Glass("OHARA", "S-FPL51", {"nd": 1.496999, "vd": 81.54, "P_g_F": 0.5375}, series="S"))
    db.save(Glass("OHARA", "S-NEW 1", {"nd": 1.5160, "HK": 500}, series="S", source="user", note="早期情報"))
    db.save(Glass("OHARA", "S-OLD", {"nd": 1.6}, series="S"))
    db.save(Glass("OHARA", "L-KEEP", {"nd": 1.6}, series="L"))
    plan = {(x[1] or x[2]).name: x for x in db.plan(r.glasses)}
    assert plan["S-NEW1"][0] == "公式化" and plan["S-OLD"][0] == "消失" and "L-KEEP" not in plan
    assert plan["S-FPL51"][0] == "変更"
    assert "nd" not in plan["S-FPL51"][3] and "P_g_F" not in plan["S-FPL51"][3]  # 丸め差と推定値では上書きしない
    db.apply(list(plan.values()), "t.agf")
    now = {name_key(g.name): g for g in db.all()}
    g = now["S-NEW1"]
    assert g.source == "catalog" and g.props["nd"] == 1.51633 and g.props["HK"] == 500 and g.note == "早期情報"
    assert now["S-OLD"].status == "廃止" and now["S-FPL51"].status == "廃止"
    assert len(db.history()) == 3
    assert not [x for x in db.plan(r.glasses) if x[0] in ("新規", "変更", "公式化")]  # 再取り込みで差分なし
    db.close()


def test_status_xref_and_promotion(tmp_path):
    db = Database(str(tmp_path / "s.db"))
    db.save(Glass("HOYA", "A1", {"nd": 1.5}, status="廃止"))
    db.save(Glass("HOYA", "A2", {"nd": 1.5}, xref={"OHARA": "(S-X 1)"}))
    db.save(Glass("HOYA", "A3", {"nd": 1.51, "P_g_F": .5, "lambda80": 390}, source="user"))
    new = [Glass("HOYA", "A1", {"nd": 1.5}), Glass("HOYA", "A2", {"nd": 1.5}, xref={"OHARA": "S-X 1"}),
           Glass("HOYA", "A3", {"nd": 1.52, "P_g_F": .55, "lambda80": 331}, calc=("P_g_F", "lambda80"))]
    plan = db.plan(new)
    assert [p[0] for p in plan] == ["変更", "変更", "公式化"]
    db.apply(plan)
    a, b, c = db.all()
    assert a.status == "" and b.xref["OHARA"] == "S-X 1"
    assert c.props == {"nd": 1.52, "P_g_F": .55, "lambda80": 390}
    db.close()


def test_generic_csv(tmp_path):
    f = tmp_path / "x.csv"
    with open(str(f), "w", newline="", encoding="cp932") as h:
        csv.writer(h).writerows([["メーカー", "硝材名", "nd", "νd", "θgF", "着色度λ80", "メモ欄", "低Tg材"],
                                 ["HOYA", "XX1", "1.7", "50", "0.55", "", "abc", "Yes"], ["", "J-ZZ", "1.8", "40", "", "390", "", ""]])
    r = importers.load(str(f), source="user")
    a, b = r.glasses
    assert a.low_tg and a.props == {"nd": 1.7, "vd": 50, "P_g_F": .55} and a.source == "user"
    assert b.maker == "HIKARI" and b.props["lambda80"] == 390
    assert "メモ欄" in " ".join(r.messages)


def test_reimport_workbook_is_unchanged(data):
    """同じブックを取り込み直しても差分が出ない"""
    r = importers.load(XLSM)
    assert len(r.glasses) == 351
    kinds = {}
    for k, *_ in data[0].plan(r.glasses):
        kinds[k] = kinds.get(k, 0) + 1
    assert kinds.get("同一") == 351 and not kinds.get("新規") and not kinds.get("変更")


def test_official_layout_with_shifted_columns(data):
    """作業列(A～C)が無く、途中に列が増えた公式ファイルを想定しても同じ値を読める"""
    sheets = dict(importers.read_sheets(XLSM))
    for name, fn, cut, at in (("HOYA", importers.parse_hoya, 3, 90), ("OHARA S", importers.parse_ohara, 2, 60)):
        a, b = importers.ImportResult(), importers.ImportResult()
        fn(sheets[name], a)
        fn([list(r[cut:at]) + ([None] if len(r) > at else []) + list(r[at:]) for r in sheets[name][1:]], b)
        assert [(g.name, g.props, g.xref) for g in a.glasses] == [(g.name, g.props, g.xref) for g in b.glasses]
        assert len(a.glasses) > 100

def test_ohara_2026_layout():
    """2025年版以降のOHARA公式Excelの見出し・単位"""
    head = [("REFRACTIVE INDICES", "nd", 1.496999), ("ABBE NUMBER", "νd", 81.6), (None, "νe", 81.0), ("ABBE NUMBER", "νd", 81.54),
            ("Δn/ΔT  relative   (10-6 K-1)", "1550(40~60)", -6.7), (None, "C'(40~60)", -6.6), (None, "d(40~60)", -6.4),
            ("CONSTANTS OF Δn/ΔT", " D0", -1.94e-5), ("THERMAL PROPERTIES", "Tg（℃）", 459), (None, "At（℃）", 488), (None, "SP（℃）", "-"),
            ("CTE α(10-7 K-1)", "(-30~70)", 133), (None, "(-60～-50)", 118), ("CONDUCTIVITY", "λ(W/(m･K))", .78),
            ("MECHANICAL PROPERTIES", "Young's (E) ", 72.7), (None, "Rigidity (G)", 28), ("SPEC. GRAVITY", "d", 3.62)]
    rows = [[None, None] + [h[0] for h in head], [None, "Glass "] + [h[1] for h in head], ["1", "S-FPL51"] + [h[2] for h in head]]
    r = importers.ImportResult()
    assert importers.parse_ohara(rows, r)
    g = r.glasses[0]
    want = {"Tg": 459, "At": 488, "density": 3.62, "E": 72.7, "G": 28, "k_thermal": .78, "cte_-30_70": 133, "cte_-60_-50": 118,
            "td_D0": -1.94e-5, "vd": 81.54, "dndT_rel_1550_40_60": -6.7, "dndT_rel_HeNe_40_60": -6.6}
    assert {k: g.props.get(k) for k in want} == want and "soften_pt" not in g.props
    assert g.calc == {"dndT_rel_HeNe_40_60"}


def test_ohara_thermal_and_units_from_workbook(data):
    g = {x.name: x for x in data[1]}["L-BSL 7"].props
    assert (g["Tg"], g["At"], g["strain_pt"], g["E"], g["G"]) == (498, 549, 464, 79.3, 32.7)


def test_coloration_switch(tmp_path):
    db = Database(str(tmp_path / "c.db"))
    db.save(Glass("HOYA", "X", {"nd": 1.95, "lambda80": 447}))
    db.apply(db.plan([Glass("HOYA", "X", {"nd": 1.95, "lambda70": 430}, status="Ref.※")]))
    g = db.all()[0]
    assert g.props == {"nd": 1.95, "lambda70": 430} and g.id in hidden_by_rule([g])
    db.close()


def test_cdgm_excel_then_agf(tmp_path):
    head = [("Glass", None), ("Code", None), ("nd", 587.56), (None, None), ("νd", None), ("K1", None), ("L1", None),
            ("λTK(μm)", None), ("Pg,F", None), ("P'g,F'", None), ("α-30/70℃(10-7/K)", None), ("E(107Pa)", None), ("CR", None),
            ("ρ(g/cm3)", None), ("HK(107Pa)", None), ("λ80 /λ5", None), ("λ70 /λ5", None), ("τ(5mm)", 400), (None, 390), (None, None),
            ("dn/dt relative(10-6/℃) for C'", "20~40"), (None, "40~60"), ("dn/dt relative(10-6/℃) for d", "20~40"), (None, "40~60")]

    def row(name, l80, l70, nd=1.80):
        return [name, "800400", nd, None, 40.0, 1.5, .01, .2, .57, .49, 71, 7683, "4a", 4.11, 405, l80, l70, .99, .98, None, 1.0, 1.1, 1.2, 1.3]
    r = importers.ImportResult()
    assert importers.parse_cdgm([[h[0] for h in head], [h[1] for h in head], row("H-LaK1", "340/290", None),
                                 row("D-LaK2", None, "360/-"), row("D-LaK2-25", None, "360/-", 1.79), ["over!"]], r)
    g = {x.name: x for x in r.glasses}
    p = g["H-LaK1"].props
    want = {"nd": 1.8, "vd": 40, "td_Ltk": .2, "P_g_F": .57, "P'_g_F'": .49, "cte_-30_70": 71, "E": 76.83, "density": 4.11, "HK": 405,
            "lambda80": 340, "lambda5": 290, "tau5_390": .98, "dndT_rel_d_40_60": 1.3, "dndT_rel_HeNe_40_60": 1.1}
    assert {k: p.get(k) for k in want} == want and len(r.glasses) == 3 and "0）" in r.messages[0]
    assert g["D-LaK2"].low_tg and g["D-LaK2"].props["lambda70"] == 360 and "lambda5" not in g["D-LaK2"].props

    db = Database(str(tmp_path / "c.db"))
    db.save(Glass("HOYA", "TAC1", {"nd": 1.8}, xref={"CDGM": "H-LAK1"}))
    db.apply(db.plan(r.glasses))
    ids = {x.name: x.id for x in db.all()}
    assert hidden_by_rule(db.all()) == {ids["H-LaK1"], ids["D-LaK2-25"]}
    assert hidden_by_rule(db.all(), False) == {ids["D-LaK2-25"]}
    # AGFは廃止の分類だけを反映し、Excelを読み直しても廃止は保たれる
    f = tmp_path / "CDGM.agf"
    body = "ED 7.2 8 4.2 0 0 0\nCD 1 0 0 0 0 0\n"
    f.write_text("NM H-LAK1 2 0 1.7 41.0 0 2 0\n" + body + "NM D-LAK2 2 0 1.8 40 0 0 0\n" + body +
                 "NM HWS1 2 0 2.6 10 0 0 0\n" + body + "LD 1.0 15.0\n")
    a = importers.load(str(f))
    assert [x.name for x in a.glasses] == ["H-LAK1", "D-LAK2"]
    db.apply(db.plan(a.glasses))
    db.apply([x for x in db.plan(r.glasses) if x[0] != "消失"])
    h = {x.name: x for x in db.all()}["H-LaK1"]
    assert h.status == "廃止" and h.props["nd"] == 1.8 and {x[0] for x in db.plan(r.glasses)} == {"同一"}
    db.close()


def _preset(name):
    return dict(presets.defaults())[name]


@pytest.mark.parametrize("text, inside, outside", [
    ("nd < -0.01*vd + 2.2", (50, 1.69), (50, 1.71)),
    ("Ｎｄ ≦ 2.2 − 0.01νd", (50, 1.70), (50, 1.71)),
    ("請求項1: 1.6 <= nd <= 1.8", (50, 1.6), (50, 1.81)),
    ("y + 1×10⁻²x > 2.2", (50, 1.71), (50, 1.69)),
    ("nd > 2(0.35+0.01(νd-0.5))", (50, 1.70), (50, 1.68)),
    ("nd > 1.6 + 0.001 * 50 ", (50, 1.66), (50, 1.64)),
    ("νd^2 > 2500", (51, 1.5), (49, 1.5)),
])
def test_line_conditions(text, inside, outside):
    f = lines.Formula(text, _preset("nd-vd(着色度)"))
    assert f.is_condition and f.satisfied(*inside) and not f.satisfied(*outside)


@pytest.mark.parametrize("text", ["", "nd", "nd =", "nd = 2 +", "θgF < 0.6", "nd = 1.5 2", "nd = __import__('os')", "nd = (1", "1 < 2",
                                  "nd = 1/0", "nd = 9^9^9^9", "nd = foo", "nd = vd.real"])
def test_line_errors(text):
    with pytest.raises(ValueError):
        lines.Formula(text, _preset("nd-vd(着色度)"))


def test_line_axis_names():
    p = dict(_preset("θgF-vd(着色度)"), y="dev_P_g_F")
    assert lines.Formula("ΔθgF > 0.01", p).satisfied(80, .02) and lines.Formula("Δθg,F + 0*νd > 0.01", p).satisfied(80, .02)
    assert lines.Formula("HK > 2FA", _preset("HK-FA(着色度)")).satisfied(100, 201)
    assert lines.Formula("dn/dT < 0", _preset("dndT")).satisfied(-1, 1.5)
    q = _preset("nd-inv_vd(着色度)")
    assert lines.Formula("νd > 40", q).satisfied(1 / 50., 1.5) and lines.Formula("x < 0.025", q).satisfied(1 / 50., 1.5)


def test_line_geometry():
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig = Figure()
    FigureCanvasAgg(fig)

    def pts(name, text, xl, yl):
        ax = fig.add_subplot(111)
        ax.set_xlim(xl)
        ax.set_ylim(yl)
        c = lines.Formula(text, _preset(name)).curves(ax)
        assert ax.get_xlim() == xl and ax.get_ylim() == yl and not ax.collections
        return c
    (x, y), = pts("nd-vd(着色度)", "nd = -0.01*vd + 2.2", (100, 10), (1.4, 2.15))
    assert max(abs(y - (2.2 - .01 * x))) < 1e-9 and max(x) - min(x) > 69.9
    (x, y), = pts("nd-vd(着色度)", "vd = 60", (100, 10), (1.4, 2.15))
    assert max(abs(x - 60)) < 1e-9 and max(y) - min(y) > .74
    (x, y), = pts("nd-inv_vd(着色度)", "nd = -0.01*vd + 2.2", (.01, .065), (1.4, 2.15))  # 逆数軸ではνdの曲線になる
    assert max(abs(y - (2.2 - .01 / x))) < 2e-3
    (x, y), = pts("θgF-vd(着色度)", "θgF = -0.00162νd + 0.6415", (100, 10), (.52, .68))
    assert max(abs(y - (.6415 - .00162 * x))) < 1e-9
    assert len(pts("nd-vd(着色度)", "1.6 <= nd <= 1.8", (100, 10), (1.4, 2.15))) == 2
    assert not pts("nd-vd(着色度)", "nd = 3", (100, 10), (1.4, 2.15))
    assert not pts("dndT", "1/x = 0", (-8, 11), (1.4, 2.05))


def test_schott_layout(tmp_path):
    head = [("", "Glass"), ("", "nd"), ("", "vd"), ("", "Colour code"), ("Constants of dispersion", "B1"), ("", "C1"),
            ("Constants for dn/dT", "D0"), ("", "D1"), ("", "D2"), ("", "E0"), ("", "E1"), ("", "lambda"),
            ("Relative temperature coefficients of refractive index [+20/+40 deg.C]", "1060nm"), ("", "e-line"),
            ("Absolute temperature coefficients of refractive index\n [-40/-20 deg.C]", " g-line"),
            ("Internal transmission", "TAUI10/400"), ("Thermal", "alpha -30/70"), ("", "Young\u00b4s modulus (E)"), ("", "Abrasion HG-J"),
            ("Refractive Indices", "  n632.8"), ("", "  P' g,F'"), ("", "  DP g,F")]

    def row(name, c):
        return [name, 1.5168, 64.17, c, 1.0, .006, 1.86e-6, 1.31e-8, -1.37e-11, 4.34e-7, 6.27e-10, .17, 2.4, 3.0, .7, .99, 7.1, 82, 90, 1.51509, .47, -.0009]
    for title, st in (("", ""), ("Inquiry glasses", "Inquiry")):
        r = importers.ImportResult()
        assert importers.parse_schott([["SCHOTT", title], [], [h[0] for h in head], [h[1] for h in head],
                                       row("N-BK7", "33/29"), row("P-X", "42/36*"), ["MD"]], r)
        a, b = r.glasses
        want = {"lambda80": 330, "lambda5": 290, "sell_A1": 1, "sell_B1": .006, "td_Ltk": .17, "dndT_rel_1060_20_40": 2.4, "dndT_rel_e_20_40": 3,
                "dndT_abs_g_-40_-20": .7, "tau10_400": .99, "cte_-30_70": 71, "E": 82, "FA": 90, "P'_g_F'": .47, "dev_P_g_F": -.0009}
        assert {k: a.props.get(k) for k in want} == want
        assert abs(a.props["dndT_rel_HeNe_20_40"] - 2.7) < .25 and a.calc == {"dndT_rel_HeNe_20_40", "dndT_rel_HeNe_40_60"}
        assert b.props["lambda70"] == 420 and "lambda80" not in b.props and b.low_tg and not a.low_tg and a.status == st
    import openpyxl  # OHARA形式と取り違えない
    wb = openpyxl.Workbook()
    for q in [["SCHOTT"], [None], [h[0] or None for h in head], [h[1] for h in head], row("N-BK7", "33/29")]:
        wb.active.append(q)
    wb.save(str(tmp_path / "x.xlsx"))
    assert [x.key for x in importers.load(str(tmp_path / "x.xlsx")).glasses] == [("SCHOTT", "N-BK7")]
    g = [Glass("SCHOTT", "Z", {"nd": 1.5}, status="Inquiry", id=1), Glass("SCHOTT", "N-BK7", {"nd": 1.5}, id=2),
         Glass("HOYA", "BSC7", {"nd": 1.5}, xref={"SCHOTT": "N-BK7"}, id=3), Glass("SUMITA", "N-BK7", {"nd": 1.5}, id=4)]
    assert hidden_by_rule(g) == {1, 2} and hidden_by_rule(g, False) == {1}


def test_sumita_layout():
    head = ["No.", "GTYPE", None, "vd", "nC'", "nd", "gF", "C't", "DgF", "HK", "Ha", "E", "Low-Range", "a-Low", "High-Range", "a-High", "Cp",
            "C80", "(C70)", "C05", "SG", "T1_thick", "T1_400", "T2_thick", "T2_400", "rel+40/+60_1548.1", "abs-40/-20_d", "Memo"]
    r = importers.ImportResult()
    assert importers.parse_sumita([["Ver"], head,
        ["1", "497815", "K-PFK80", 81.5, 1.49543, 1.497, .538, .87, .0309, 354, 450, 796, "-30/+70", 134, "+100/+300", 154, 676, 34, None, 27, 3.6, 3, .999,
         10, .998, -6.7, -7.5, "Optical Glass for Precision Molding"],
        ["2", "755275", "K-SFLD4", 27.5, 1.74, 1.755, .6, .8, .01, 500, 200, 900, "-30/+70", 90, "+50/+250", 100, 600, None, 41, 36, 3.1, 10, .9, 25, .8,
         1, 1, "Schott Type"]], r)
    a, b = r.glasses
    want = {"P_g_F": .538, "P'_C'_t": .87, "dev_P_g_F": .0309, "FA": 450, "E": 79.6, "cte_-30_70": 134, "cte_100_300": 154, "cp": .676,
            "lambda80": 340, "lambda5": 270, "density": 3.6, "tau3_400": .999, "tau10_400": .998, "dndT_rel_1548_40_60": -6.7, "dndT_abs_d_-40_-20": -7.5}
    assert {k: a.props.get(k) for k in want} == want and a.low_tg and not b.low_tg
    assert b.props["lambda70"] == 410 and b.props["tau25_400"] == .8 and b.props["cte_50_250"] == 100


def test_agf_wrapped_lines_and_variants(tmp_path):
    cd = "CD 2.188268550E+000 -9.190447240E-003 -1.116210710E-004 9.263728150E-003 \n7.349007330E-005 4.197242420E-006 -1.154122030E-007 0.0 \n0.0 0.0\n"
    f = tmp_path / "NIKON-HIKARI.AGF"
    f.write_text("CC\nNM J-FK5 13 1 1.487490 70.318793 0 0 1\nGC \nED 8.9 0 2.45 0.0027 0 0\n" + cd +
                 "TD -8.08E-006 1.81E-008 -1.84E-012 3.75E-007 \n3.02E-010 1.69E-001 2.3E+001\nOD -1.0 -1.0\nLD 0.3 2.0\n")
    g, = importers.load(str(f)).glasses
    assert g.maker == "HIKARI" and abs(g.props["n_g"] - 1.49596) < 2e-4 and "dndT_rel_HeNe_40_60" in g.calc
    f.write_text(f.read_text().replace("TD -8.08E-006", "TD -8.08E+000"))
    r = importers.load(str(f))
    assert "dndT_rel_HeNe_40_60" not in r.glasses[0].props and "J-FK5" in " ".join(r.messages)
    f = tmp_path / "sumita(m).agf"
    f.write_text("CC\n" + "".join("NM %s 1 1 1.5 60 0 %s 0\nED 7 8 2.5 0 0\nCD 2.25 0 0 0 0 0\n" % q for q in (
        ("K-VC90", 0), ("K-VC90(M)", 0), ("K-VC90(S)", 0), ("BK7", 2))))
    a = importers.load(str(f)).glasses
    assert [(x.name, x.low_tg, x.status) for x in a] == [("K-VC90", True, ""), ("BK7", False, "廃止")]


def test_range_filter():
    g = [Glass("A", "a", {"nd": 1.8, "density": 4.0}, id=1), Glass("A", "b", {"nd": 1.9}, id=2), Glass("A", "c", {"nd": 1.7, "density": 3.0}, id=3),
         Glass("A", "d", {"nd": 1.7}, id=4)]
    c = [{"key": "nd", "lo": 1.8, "hi": None, "on": True}, {"key": "density", "lo": None, "hi": 4.0, "on": True}]
    hit, unknown = search.matching(g, c)
    assert [x.id for x in hit] == [1] and [x.id for x in unknown] == [2]  # 境界は含む。他の条件で落ちるものは「不明」にしない
    c[1]["on"] = False
    assert [x.id for x in search.matching(g, c)[0]] == [1, 2]
    assert len(search.matching(g, [{"key": "nd", "lo": None, "hi": None, "on": True}])[0]) == 4


def test_similar_glasses():
    t = Glass("HOYA", "T", {"nd": 1.5, "vd": 60, "P_g_F": .54}, xref={"OHARA": "S-A 1", "CDGM": "（H-B）"}, id=1)
    g = [t, Glass("OHARA", "S-A1", {"nd": 1.505, "vd": 60, "P_g_F": .54}, id=2), Glass("CDGM", "H-B", {"nd": 1.5, "vd": 61, "P_g_F": .54}, id=3),
         Glass("X", "N", {"nd": 1.5, "vd": 60}, id=4), Glass("X", "O", {"nd": 1.5, "vd": 60, "P_g_F": .54}, status="廃止", id=5),
         Glass("X", "E", {"density": 3}, id=6)]
    r = search.similar(t, g)
    assert [(round(s, 6), x.id) for s, x in r] == [(1, 2), (1, 4), (2, 3)]
    assert [x.id for _, x in search.similar(t, g, within=True)] == [2]
    assert [x.id for _, x in search.similar(t, g, old=True)][0] == 5
    assert [x.id for _, x in search.similar(t, g, makers={"CDGM"})] == [3]
    assert [x.id for _, x in search.similar(t, g, {"nd": None, "vd": .5, "P_g_F": None}, within=True)] == [2, 4]
    assert [search.equivalent(t, x) for x in g[1:4]] == ["○", "△", ""] and search.equivalent(g[1], t) == "○"


def test_diff_text():
    from glasscat.compare import diff_text
    assert [diff_text(*q) for q in ((1.518250, 1.518251), (64.1, 64.14), (63, 73), (2.52, 2.52), (None, 1), (1.5, None))] == [
        "1.51825 (-0.000001)", "64.1 (-0.04)", "63 (-10)", "2.52 (0)", "", "1.5"]


def test_label_modes_and_drag(data):
    from matplotlib.backend_bases import MouseEvent
    from glasscat import app
    from glasscat.plotview import PlotView, _text_box
    keep = app.setup()  # noqa: F841
    _, glasses, pre = data
    p = dict(pre["nd-vd(着色度)"], offsets={})
    v = PlotView()
    v.resize(1000, 800)
    v.canvas.resize(1000, 760)
    count = []
    v.labelsChanged.connect(lambda a, b: count.append((a, b)))
    v.draw_map(glasses, p)

    def boxes():
        r = v.canvas.get_renderer()
        q = v.ax.transData.transform([t.xy for t in v.texts.values()])
        return {k: _text_box(t, r) for (k, t), c in zip(v.texts.items(), q) if t.get_visible() and v.ax.bbox.contains(*c)}
    b = list(boxes().values())
    assert not any(min(x.x1, y.x1) - max(x.x0, y.x0) > .5 and min(x.y1, y.y1) - max(x.y0, y.y0) > .5 for i, x in enumerate(b) for y in b[:i])
    few, total = count[-1]
    assert 0 < few == len(b) < total and p["offsets"] == {}  # 間引きでは保存位置を変えない
    hidden = next(g for g, _, _, _ in v.points if not v.texts[v.keys[g.id]].get_visible())
    v.select(hidden)
    assert v.texts[v.keys[hidden.id]].get_visible()  # 選んだ硝材は必ず出す
    v.ax.set_xlim(66, 62)
    v.ax.set_ylim(1.5, 1.54)
    v.update_labels()
    assert count[-1][0] / count[-1][1] > few / total  # 拡大すると出る割合が増える
    v.set_label_mode("all")
    assert count[-1][0] == count[-1][1]
    v.set_label_mode("sel")
    d = np.hypot(*(v.xy - v.xy[0]).T / [[90], [.75]])
    near = [v.points[i][0].id for i in np.argsort(d)[:8]]
    v.ax.set_xlim(100, 10)
    v.ax.set_ylim(1.4, 2.15)
    v.set_pinned(near)
    assert {t.glass.id for t in v.texts.values() if t.get_visible()} == {hidden.id} | set(near)
    b = list(boxes().values())  # 集まっていても重ねない
    assert len(b) >= 8 and not any(min(x.x1, y.x1) - max(x.x0, y.x0) > .5 and min(x.y1, y.y1) - max(x.y0, y.y0) > .5 for i, x in enumerate(b) for y in b[:i])
    a, b = Glass("A", "a", {"nd": 1.6, "vd": 50}, id=1), Glass("B", "b", {"nd": 1.6, "vd": 50}, id=2)
    v.draw_map([a, b], p)
    v.selected = None
    seen = []
    for _ in range(3):  # 同じ位置の硝材は、クリックのたびに切り替わる
        seen.append(v._pick(v.points[0]).id)
        v.selected = seen[-1]
    assert seen == [1, 2, 1]
    # 点に重なったラベル: 動かせばラベル、動かさなければ点
    v.set_label_mode("auto")
    v.draw_map(glasses, p)
    clicked = []
    v.glassClicked.connect(clicked.append)
    i = next(i for i, q in enumerate(v.points) if v.texts[v.keys[q[0].id]].get_visible())
    t = v.texts[v.keys[v.points[i][0].id]]
    x, y = v.ax.transData.transform(v.xy[i])
    t.xyann = (-10, 0)
    v._text_at = lambda ev: t

    def ev(name, x, y):
        v.canvas.callbacks.process(name, MouseEvent(name, v.canvas, x, y, 1))
    ev("button_press_event", x, y)
    ev("button_release_event", x, y)
    assert len(clicked) == 1 and p["offsets"] == {}
    ev("button_press_event", x, y)
    ev("motion_notify_event", x + 40, y + 30)
    ev("button_release_event", x + 40, y + 30)
    assert len(clicked) == 1 and list(p["offsets"]) == [t.key]


def test_similar_dialog_closes(data, tmp_path):
    import sip
    from PyQt5 import QtCore
    from glasscat import app
    keep = app.setup()
    p = str(tmp_path / "g.db")
    data[0].con.commit()
    shutil.copy(data[0].path, p)
    w = app.MainWindow(p)
    w.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    for how in ("close", "reject", "button"):
        d = app.SimilarDialog(w, w.glasses[0])
        w.similar = d
        d.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        d.show()
        assert w.plot.pinned
        d.btn_close.click() if how == "button" else getattr(d, how)()
        keep.processEvents()
        assert (sip.isdeleted(d) or not d.isVisible()) and w.similar is None and not w.plot.pinned
    w.close()
