"""分散式からの光学定数計算、AGFのデータからの着色度・dn/dT推定"""
import math

from .fields import LINES

# AGF (Zemax) の分散式番号
AGF_FORMULAS = {
    1: "Schott", 2: "Sellmeier 1", 3: "Herzberger", 4: "Sellmeier 2", 5: "Conrady", 6: "Sellmeier 3",
    7: "Handbook of Optics 1", 8: "Handbook of Optics 2", 9: "Sellmeier 4", 10: "Extended",
    11: "Sellmeier 5", 12: "Extended 2", 13: "Extended 3",
}


def index(formula, c, lam):
    """AGF分散式で波長lam[µm]の屈折率を求める"""
    c = list(c) + [0.0] * (12 - len(c))
    w = lam * lam
    if formula in (2, 6, 11):
        n2 = 1 + sum(c[i] * w / (w - c[i + 1]) for i in range(0, {2: 6, 6: 8, 11: 10}[formula], 2) if c[i])
    elif formula == 1:
        n2 = c[0] + c[1] * w + c[2] / w + c[3] / w ** 2 + c[4] / w ** 3 + c[5] / w ** 4
    elif formula == 3:
        L = 1 / (w - 0.028)
        return c[0] + c[1] * L + c[2] * L * L + c[3] * w + c[4] * w ** 2 + c[5] * w ** 3
    elif formula == 4:
        n2 = 1 + c[0] + c[1] * w / (w - c[2] ** 2) + c[3] / (w - c[4] ** 2)
    elif formula == 5:
        return c[0] + c[1] / lam + c[2] / lam ** 3.5
    elif formula == 7:
        n2 = c[0] + c[1] / (w - c[2]) - c[3] * w
    elif formula == 8:
        n2 = c[0] + c[1] * w / (w - c[2]) - c[3] * w
    elif formula == 9:
        n2 = c[0] + c[1] * w / (w - c[2]) + c[3] * w / (w - c[4])
    elif formula == 10:
        n2 = c[0] + c[1] * w + sum(c[i] / w ** (i - 1) for i in range(2, 8))
    elif formula == 12:
        n2 = c[0] + c[1] * w + sum(c[i] / w ** (i - 1) for i in range(2, 6)) + c[6] * w ** 2 + c[7] * w ** 3
    elif formula == 13:
        n2 = c[0] + c[1] * w + c[2] * w ** 2 + sum(c[i] / w ** (i - 2) for i in range(3, 9))
    else:
        raise ValueError("未対応の分散式番号: %s" % formula)
    return math.sqrt(n2)


def constants(formula, c):
    """分散式 → nd, νd, θgF などの辞書"""
    n = {k: index(formula, c, v) for k, v in LINES.items()}
    out = {"nd": n["d"], "ne": n["e"]}
    for k in ("t", "s", "r", "C", "F", "g", "h", "i", "HeNe", "C'", "F'"):
        out["n_" + k] = n[k]
    out["vd"] = (n["d"] - 1) / (n["F"] - n["C"])
    out["ve"] = (n["e"] - 1) / (n["F'"] - n["C'"])
    out["P_g_F"] = (n["g"] - n["F"]) / (n["F"] - n["C"])
    return {k: round(v, {"vd": 2, "ve": 2, "P_g_F": 4}.get(k, 6)) for k, v in out.items()}


def coloration(tau10, n_of, nd):
    """内部透過率(10mm厚, {nm: τ})から着色度を推定。

    着色度は反射損失込みの透過率が80%（高屈折率材は70%）になる波長。5nm単位のカタログ値と
    完全には一致しないので、推定値として扱う。
    """
    lams = sorted(l for l in tau10 if 280 <= l <= 700)

    def trans(l):
        n = n_of(l / 1000.0)
        return tau10[l] * 2 * n / (n * n + 1)

    pts = [(l, trans(l)) for l in lams]
    out = {}
    for key, level in ((("lambda80", 0.80),) if nd < 1.84 else (("lambda70", 0.70),)):
        for (l0, t0), (l1, t1) in zip(pts[:-1], pts[1:]):
            if t0 < level <= t1:
                out[key] = round(l0 + (l1 - l0) * (level - t0) / (t1 - t0))
                break
    return out


def dndt_hene(props):
    """He-Ne線のdn/dTが無い硝材について、C'線とd線から補間する {キー: 値}"""
    w = (LINES["HeNe"] ** -2 - LINES["C'"] ** -2) / (LINES["d"] ** -2 - LINES["C'"] ** -2)
    out = {}
    for k, a in props.items():
        if k.startswith("dndT_rel_C'_"):
            r = k[len("dndT_rel_C'_"):]
            b = props.get("dndT_rel_d_" + r)
            if b is not None and "dndT_rel_HeNe_" + r not in props:
                out["dndT_rel_HeNe_" + r] = round(a + (b - a) * w, 1)
    return out


def dndt_from_constants(props, tref=20.0):
    """温度係数の定数(td_*)から、He-Ne線の相対dn/dTを求める {キー: 値}（SCHOTT・SUMITAの公表値と0.1以内で一致）"""
    td = [props.get("td_" + k) for k in ("D0", "D1", "D2", "E0", "E1", "Ltk")]
    n = props.get("n_HeNe")
    if n is None and props.get("n_C'") is not None and props.get("nd") is not None:
        w = (LINES["HeNe"] ** -2 - LINES["C'"] ** -2) / (LINES["d"] ** -2 - LINES["C'"] ** -2)
        n = props["n_C'"] + (props["nd"] - props["n_C'"]) * w
    if None in td or n is None or not any(td[:5]):
        return {}
    return {"dndT_rel_HeNe_%d_%d" % r: round(dndt_rel(td + [tref], n, LINES["HeNe"], *r), 1) for r in ((20, 40), (40, 60))}


def dndt_rel(td, n, lam, t0, t1):
    """AGFのTD係数から、t0～t1℃の相対dn/dT平均 [10-6/℃]。td=(D0,D1,D2,E0,E1,Ltk[,Tref])"""
    d0, d1, d2, e0, e1, ltk = td[:6]
    tref = td[6] if len(td) > 6 else 25.0

    def dn_abs(t):
        x = t - tref
        s = ltk * abs(ltk)
        return (n * n - 1) / (2 * n) * (d0 * x + d1 * x ** 2 + d2 * x ** 3 + (e0 * x + e1 * x ** 2) / (lam * lam - s))

    def nair(t):
        w = lam * lam
        nref = 1 + 1e-8 * (6432.8 + 2949810 * w / (146 * w - 1) + 25540 * w / (41 * w - 1))
        return 1 + (nref - 1) / (1 + (t - 15) * 3.4785e-3)

    nabs = n * nair(tref)
    return ((nabs + dn_abs(t1)) / nair(t1) - (nabs + dn_abs(t0)) / nair(t0)) / (t1 - t0) * 1e6
