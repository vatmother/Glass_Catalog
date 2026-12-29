"""グラフ設定（Excelの各グラフシートに相当）"""
import copy

COLORS = ["#008000", "#FFA500", "#FF0000", "#0000FF", "#EE82EE", "#808080"]
COLOR_NAMES = ["緑", "橙", "赤", "青", "紫", "灰"]

L80 = [[None, 385], [385, 405], [405, 425], [425, 445], [None, None], [445, None]]
CTE = [[None, 50], [50, 60], [60, 70], [70, 80], [80, 90], [90, None]]
VD = [[None, 30], [30, 40], [40, 50], [50, 60], [60, 70], [70, None]]


def _p(x, y, c, bins, xr, yr, c2=None, xinv=False, xrev=False, yright=False, override=False, normal=False):
    return {
        "x": x, "y": y, "color": c, "color2": c2, "x_inv": xinv, "y_inv": False, "bins": bins,
        "x_range": xr[:2], "x_step": xr[2:], "y_range": yr[:2], "y_step": yr[2:],
        "x_rev": xrev, "y_right": yright, "label_angle": 0, "font_size": 8, "labels": True,
        "compat": True, "override": override, "normal_line": normal,
        "normal_ref": [["NSL7", 60.49, 0.5436], ["PBM2", 36.26, 0.5828]], "offsets": {},
    }


DNDT = "dndT_rel_HeNe_40_60"
DEFAULTS = [
    ("nd-vd(着色度)", _p("vd", "nd", "lambda80", L80, [10, 100, 5, 1], [1.4, 2.15, .05, .01], "lambda70",
                      xrev=True, yright=True, override=True)),
    ("nd-inv_vd(着色度)", _p("vd", "nd", "lambda80", L80, [.01, .065, .005, .001], [1.4, 2.15, .05, .01], "lambda70",
                          xinv=True, override=True)),
    ("θgF-vd(着色度)", _p("vd", "P_g_F", "lambda80", L80, [10, 100, 5, 1], [.52, .68, .01, .002], "lambda70",
                       xrev=True, yright=True, override=True, normal=True)),
    ("比重d(vd)", _p("density", "nd", "vd", VD, [2, 7, .5, .1], [1.4, 2.15, .05, .01], override=True)),
    ("線膨張係数(着色度)", _p("vd", "cte_-30_70", "lambda80", L80, [10, 100, 5, 1], [40, 150, 5, 1], "lambda70",
                       xrev=True, yright=True)),
    ("HK-FA(着色度)", _p("FA", "HK", "lambda80", L80, [0, 600, 20, 5], [300, 800, 20, 5], "lambda70")),
    ("dndT", _p(DNDT, "nd", "cte_-30_70", CTE, [-8, 11, 1, .2], [1.4, 2.05, .05, .01])),
]


def defaults():
    return copy.deepcopy(DEFAULTS)


def color_of(preset, props):
    """色分け。Excelマクロと同じ条件判定。値が無い硝材はNone（Excelでは0扱いで緑になっていた）"""
    vals = [props[k] for k in (preset["color"], preset["color2"]) if k and props.get(k) is not None]
    if not vals:
        return None
    v = max(vals)
    for i, (lo, hi) in enumerate(preset["bins"]):
        if lo is None and hi is None:
            continue
        if (lo is None or v >= lo) and (hi is None or v < hi):
            return COLORS[i]
    return None


def axis_value(preset, axis, props):
    v = props.get(preset[axis])
    if v is None:
        return None
    if preset[axis + "_inv"]:
        return 1.0 / v if v else None
    return v


def normal_line(preset):
    """正常分散直線 θgF = a*νd + b"""
    (_, x1, y1), (_, x2, y2) = preset["normal_ref"]
    a = (y1 - y2) / (x1 - x2)
    return a, y1 - a * x1


def visible(glasses, preset, hidden, groups_off=(), user=True, low_tg="all"):
    """プロット対象を返す。hiddenはdb.hidden_by_ruleの結果"""
    out = []
    for g in glasses:
        if g.group in groups_off or (not user and g.source == "user"):
            continue
        if low_tg != "all" and g.low_tg != (low_tg == "only"):
            continue
        show = g.id not in hidden
        if g.visibility != "auto" and (preset["override"] or g.source == "user"):
            show = g.visibility == "show"
        if show:
            out.append(g)
    return out
