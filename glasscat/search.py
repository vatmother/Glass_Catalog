"""硝材の検索: 特性の範囲での絞り込みと、光学特性の近い硝材探し（画面に依存しない部分）"""
import math

from .db import inactive
from .fields import name_key

NEAR_KEYS = ["nd", "vd", "P_g_F"]
TOLERANCE = {"nd": 0.005, "vd": 0.5, "P_g_F": 0.003}  # 近さを測る物差し（許容差）の初期値


def active(conds):
    """使う条件だけを返す。条件は {"key", "lo", "hi", "on"}"""
    return [c for c in conds if c.get("on", True) and c["key"] and (c["lo"] is not None or c["hi"] is not None)]


def matching(glasses, conds):
    """全条件（下限以上・上限以下）を満たす硝材と、値が無くて判定できなかった硝材を返す"""
    conds, hit, unknown = active(conds), [], []
    for g in glasses:
        missing = False
        for c in conds:
            v = g.props.get(c["key"])
            if v is None:
                missing = True
            elif (c["lo"] is not None and v < c["lo"]) or (c["hi"] is not None and v > c["hi"]):
                break
        else:
            (unknown if missing else hit).append(g)
    return hit, unknown


def similar(target, glasses, tol=None, within=False, makers=None, old=False):
    """targetに近い順の [(近さ, 硝材)]。

    近さ = √Σ(差/許容差)²。小さいほど近い。候補に値の無い特性は「許容差ちょうどの差」とみなす。
    within: 全特性が許容差以内のものだけ（値の無いものは除く）／ old: 廃止品・参考品・受注品も含める
    """
    tol = {k: t for k, t in (TOLERANCE if tol is None else tol).items() if t and target.props.get(k) is not None}
    out = []
    for g in glasses:
        if g.id == target.id or (makers is not None and g.maker not in makers):
            continue
        if not old and (inactive(g) or g.status == "Inquiry"):
            continue
        r = [None if g.props.get(k) is None else abs(g.props[k] - target.props[k]) / t for k, t in tol.items()]
        if not r or all(x is None for x in r) or (within and any(x is None or x > 1 + 1e-9 for x in r)):
            continue
        out.append((math.sqrt(sum((1.0 if x is None else x) ** 2 for x in r)), g))
    return sorted(out, key=lambda q: (q[0], q[1].maker, q[1].name))


def equivalent(a, b):
    """メーカーの対応表での関係。"○"=同等品、"△"=括弧付き（近い品）、""=記載なし"""
    for p, q in ((a, b), (b, a)):
        x = p.xref.get(q.maker, "")
        if x and name_key(x.strip("()（） ")) == name_key(q.name):
            return "△" if x.strip()[0] in "(（" else "○"
    return ""
