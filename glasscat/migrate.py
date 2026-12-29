"""ガラスカタロググラフ化.xlsm からの初期データ作成

使い方: python -m glasscat.migrate <xlsm> <出力db>
"""
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

from . import presets
from .db import Database, Glass, name_key, ohara_series, same_value
from .importers import ImportResult, maker_from_name, parse_generic, parse_hoya, parse_ohara, read_sheets

C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
# グラフシート名 → チャートXML番号（ブック内の並び順）
CHARTS = {"dndT": 2, "HK-FA(着色度)": 3, "線膨張係数(着色度)": 4, "比重d(vd)": 5, "θgF-vd(着色度)": 6,
          "nd-inv_vd(着色度)": 7, "nd-vd(着色度)": 8}


def read_chart(z, no):
    """{系列名: (x, y, ラベル移動量(グラフ全体に対する比率) or None)}"""
    out = {}
    for ser in ET.fromstring(z.read("xl/charts/chart%d.xml" % no)).iter(C + "ser"):
        nm = ser.find(C + "tx/" + C + "v")
        vals = [ser.find(C + t + "/" + C + "numLit/" + C + "pt/" + C + "v") for t in ("xVal", "yVal")]
        if nm is None or None in vals:
            continue
        lay = ser.find("%sdLbls/%sdLbl/%slayout/%smanualLayout" % (C, C, C, C))
        off = None
        if lay is not None:
            off = [float(e.get("val")) if e is not None else 0.0 for e in (lay.find(C + "x"), lay.find(C + "y"))]
        out[nm.text.strip()] = (float(vals[0].text), float(vals[1].text), off)
    return out


def migrate(xlsm, dbpath):
    if os.path.exists(dbpath):
        raise SystemExit("既に存在します: %s" % dbpath)
    sheets = dict(read_sheets(xlsm))
    log = []
    res = ImportResult()
    parse_ohara(sheets["OHARA S"], res)
    parse_ohara(sheets["OHARA L"], res)
    parse_hoya(sheets["HOYA"], res)
    for g in res.glasses:
        g.origin = os.path.basename(xlsm)
    log += res.messages
    by = {name_key(g.name): g for g in res.glasses}
    catalog = set(by)

    def add(name, maker, props, src, low=None):
        """カタログシートに無い硝材を補う。カタログ記載の硝材は値を変えない"""
        k = name_key(name)
        g = by.get(k)
        if g is None:
            maker = "OHARA" if maker.startswith("OHARA") else maker
            if maker == "その他":
                maker = maker_from_name(name) or maker
            g = by[k] = Glass(maker, name, low_tg=low, origin=os.path.basename(xlsm), note=src + "から移行。")
            g.series = ohara_series(g.name) if maker == "OHARA" else ""
        for p, v in props.items():
            cur = g.props.get(p)
            if cur is None:
                g.props[p] = v
            elif not same_value(cur, v):
                log.append("値の食い違い %s %s: 採用 %s / %s の値 %s" % (g.name, p, cur, src, v))
        return g

    # グラフシートの「追加済み」表。nd-vdを優先する
    P = dict(presets.defaults())
    for sheet in ["nd-vd(着色度)", "nd-inv_vd(着色度)", "θgF-vd(着色度)", "比重d(vd)", "線膨張係数(着色度)", "HK-FA(着色度)", "dndT"]:
        p = P[sheet]
        for r in sheets[sheet][7:]:
            if len(r) > 33 and r[28] and all(isinstance(v, (int, float)) for v in r[31:34]):
                add(r[28], r[29], {p["x"]: r[31], p["y"]: r[32], p["color"]: r[33]}, "Excelの追加済み表", r[30] == "Yes")
    for r in sheets["260911"][1:]:
        if r[1]:
            add(r[1], r[0], {k: v for k, v in zip(("nd", "vd", "P_g_F", "density"), r[2:6]) if isinstance(v, (int, float))},
                "Excelの260911シート")

    # 保存済みチャート: 手動で動かしたラベル位置、手動で消した/足した硝材
    with zipfile.ZipFile(xlsm) as z:
        charts = {s: read_chart(z, n) for s, n in CHARTS.items()}
    for s, ch in charts.items():
        P[s]["offsets"] = {name_key(n): v[2] for n, v in ch.items() if v[2]}
        if not P[s]["override"]:
            continue
        for n, (x, y, _) in ch.items():
            if name_key(n) not in catalog and (name_key(n) not in by or "チャート" in by[name_key(n)].note):
                maker = maker_from_name(n) or "HOYA"
                add(n, maker, {P[s]["x"]: round(1 / x, 6) if P[s]["x_inv"] else x, P[s]["y"]: y}, "Excelのチャート")
    for n in ("TAC8P", "FDS90-SGP"):
        if n in charts["線膨張係数(着色度)"]:
            add(n, "HOYA", {"cte_-30_70": charts["線膨張係数(着色度)"][n][1]}, "Excelのチャート")
    main = {name_key(n) for n in charts["nd-vd(着色度)"]}

    from .db import hidden_by_rule
    glasses = list(by.values())
    for i, g in enumerate(glasses):
        g.id = i
    hidden = hidden_by_rule([g for g in glasses if name_key(g.name) in catalog])
    for g in glasses:
        k = name_key(g.name)
        if k in catalog and g.id not in hidden and k not in main:
            g.visibility = "hide"
            g.note += "Excelのチャートで手動削除されていた硝材。"
        elif g.id in hidden and k in main:
            g.visibility = "show"
            g.note += "Excelのチャートに手動追加されていた硝材。"

    db = Database(dbpath)
    for g in glasses:
        g.id = None
        db.save(g, commit=False)
    db.con.commit()
    db.set_setting("presets_excel", [[n, P[n]] for n, _ in presets.DEFAULTS])
    db.close()
    return log, glasses


if __name__ == "__main__":
    for line in migrate(sys.argv[1], sys.argv[2])[0]:
        print(line)
