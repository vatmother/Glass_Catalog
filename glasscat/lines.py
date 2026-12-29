"""グラフに重ねる直線・曲線の式（特許の条件式など）

例: nd = -0.01*vd + 2.2 ／ θgF + 0.0016νd < 0.6415 ／ 1.6 <= nd <= 1.8 ／ 請求項1: νd > 60
特性名は常にカタログの値を表す。x, y はグラフの軸の値（逆数表示なら逆数）を表す。
"""
import re

import numpy as np

from . import presets
from .fields import ALIASES, label, norm

COLORS = ["#C00000", "#0070C0", "#7030A0", "#00803C", "#C55A11", "#404040"]
_EXTRA = {
    "P_g_F": ["θgf", "θg-f", "θg,f", "pgf", "pg,f"], "dev_P_g_F": ["Δθgf", "Δθg-f", "Δθg,f", "Δpgf", "Δpg,f"],
    "cte_-30_70": ["α", "cte"], "vd": ["νd", "vd"], "ve": ["νe", "ve"], "density": ["比重", "ρ"],
}
_SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_NUM = re.compile(r"\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?")
_CMP = ("<=", ">=", "<", ">", "=")
_LETTER = r"a-zα-ωΔδ"


def _names(key):
    out = {a for a, k in ALIASES.items() if k == key} | set(_EXTRA.get(key, ()))
    out |= {norm(key), norm(label(key))}
    return {a.lower() for a in out if a}


class Formula(object):
    """1つの式。グラフ設定の軸に合わせて解釈する。解釈できなければValueError"""

    def __init__(self, text, preset):
        self.text, self.preset = str(text).strip(), preset
        body = self.text
        m = re.match(r"^[^:：]*[:：]", body)  # 「請求項1: 式」のような名前
        if m:
            body = body[m.end():]
        sides, self.ops = self._tokens(body)
        if not self.ops:
            raise ValueError("「=」か不等号を入れてください")
        self.sides = []
        for s in sides:
            if not s:
                raise ValueError("「=」や不等号の片側が空です")
            try:
                self.sides.append(compile("".join(s), "<式>", "eval"))
            except (SyntaxError, ValueError):
                raise ValueError("式の書き方を確認してください（かっこや演算子の過不足など）")
        for a, b in zip(sides, sides[1:]):
            if not {"PX", "PY", "VX", "VY"} & set(a + b):
                raise ValueError("軸の特性（%s、%s）が入っていません" % (label(preset["x"]), label(preset["y"])))
        try:  # 0での割り算や桁あふれなど、計算できない式を先に見つける
            with np.errstate(all="ignore"):
                ok = any(np.isfinite(f).any() for f in self.values(np.array([.013, 1.7, 57.]), np.array([.57, 1.61, 83.])))
        except (ArithmeticError, TypeError, ValueError):
            ok = False
        if not ok:
            raise ValueError("計算できない式です")

    @property
    def is_condition(self):
        return any(o != "=" for o in self.ops)

    def _tokens(self, text):
        if re.search(r"[\d.]\s+[\d.]", text):  # 空白を詰めると別の数になってしまう
            raise ValueError("数と数の間に演算子がありません")
        s = re.sub("[⁰¹²³⁴-⁹⁺⁻]+", lambda m: "^(%s)" % m.group().translate(_SUP), text)
        s = norm(s).lower()
        for a, b in (("−", "-"), ("–", "-"), ("×", "*"), ("·", "*"), ("・", "*"), ("÷", "/"), ("≧", ">="), ("≥", ">="), ("⩾", ">="),
                     ("≦", "<="), ("≤", "<="), ("⩽", "<="), ("=>", ">="), ("=<", "<="), ("==", "="), ("^", "**")):
            s = s.replace(a, b)
        names = {"y": "PY", "x": "PX"}
        names.update({a: "VY" for a in _names(self.preset["y"])})
        names.update({a: "VX" for a in _names(self.preset["x"])})
        pat = re.compile("(?:%s)(?![%s])" % ("|".join(re.escape(a) for a in sorted(names, key=len, reverse=True)), _LETTER))
        sides, ops, i, prev = [[]], [], 0, None  # prev: 直前が値(数・特性・閉じかっこ)なら "v"
        while i < len(s):
            c = next((o for o in _CMP if s.startswith(o, i)), None)
            if c:
                ops.append(c)
                sides.append([])
                i, prev = i + len(c), None
                continue
            m = pat.match(s, i)
            if m:
                if prev:
                    sides[-1].append("*")  # 0.0016νd のような掛け算の省略
                sides[-1].append(names[m.group()])
                i, prev = m.end(), "v"
                continue
            m = _NUM.match(s, i)
            if m:
                if prev:
                    raise ValueError("「%s」の前に演算子がありません" % m.group())
                sides[-1].append(repr(float(m.group())))
                i, prev = m.end(), "v"
                continue
            if s.startswith("**", i):
                sides[-1].append("**")
                i, prev = i + 2, None
                continue
            if s[i] in "+-*/()":
                if s[i] == "(" and prev:
                    sides[-1].append("*")
                sides[-1].append(s[i])
                prev = "v" if s[i] == ")" else None
                i += 1
                continue
            w = re.match(r"[%s][%s0-9]*" % (_LETTER, _LETTER), s[i:])
            w = w.group() if w else s[i]
            if w in ALIASES or any(w in _names(k) for k in _EXTRA):
                raise ValueError("「%s」はこのグラフの軸にありません。使えるのは %s、%s です" % (
                    w, label(self.preset["x"]), label(self.preset["y"])))
            raise ValueError("「%s」を解釈できません" % w)
        return sides, ops

    def _sides(self, px, py):
        vx = 1.0 / px if self.preset["x_inv"] else px
        vy = 1.0 / py if self.preset["y_inv"] else py
        env = {"__builtins__": {}, "PX": px, "PY": py, "VX": vx, "VY": vy}
        return [eval(c, env) for c in self.sides]  # 中身は数値・軸の変数・四則演算だけ（_tokensで限定）

    def values(self, px, py):
        """隣り合う辺の差。0になる所が境界線"""
        v = self._sides(px, py)
        return [np.asarray(a - b, dtype=float) * np.ones_like(px) for a, b in zip(v, v[1:])]

    def satisfied(self, px, py):
        """軸の値(px, py)の硝材が不等式を満たすか。「=」は境界線を描くだけで条件にしない"""
        with np.errstate(all="ignore"):
            d = [float(f[0]) for f in self.values(np.array([float(px)]), np.array([float(py)]))]
        test = {"<": lambda v: v < 0, "<=": lambda v: v <= 1e-12, ">": lambda v: v > 0, ">=": lambda v: v >= -1e-12}
        return all(o == "=" or (np.isfinite(v) and test[o](v)) for o, v in zip(self.ops, d))

    def curves(self, ax, n=161):
        """いま見えている範囲の境界線。[(xの配列, yの配列)]"""
        X, Y = np.meshgrid(np.linspace(*(ax.get_xlim() + (n,))), np.linspace(*(ax.get_ylim() + (n,))))
        out = []
        with np.errstate(all="ignore"):
            for k, Z in enumerate(self.values(X, Y)):
                fin = np.isfinite(Z)
                if not fin.any() or Z[fin].min() > 0 or Z[fin].max() < 0:
                    continue
                cs = ax.contour(X, Y, np.ma.masked_invalid(Z), levels=[0.0], colors="k")
                segs = [np.array(q) for q in cs.allsegs[0] if len(q) > 1]
                for c in list(cs.collections):
                    c.remove()
                lim = np.median(np.abs(Z[fin]))
                for q in segs:  # 1/x の符号反転のような、0を通らない境目は線にしない
                    f = np.abs(self.values(q[:, 0], q[:, 1])[k])
                    if np.median(f) <= lim * 0.05 or lim == 0:
                        out.append((q[:, 0], q[:, 1]))
        return out


def parse_all(preset):
    """グラフ設定の式のうち、有効で解釈できるもの [(Formula, 色)]"""
    out = []
    for d in preset.get("lines", ()):
        if d["on"] and d["expr"].strip():
            try:
                out.append((Formula(d["expr"], preset), d["color"]))
            except ValueError:
                pass
    return out


def matching(glasses, preset, formulas):
    """全ての不等式を満たす硝材"""
    out = []
    for g in glasses:
        x, y = presets.axis_value(preset, "x", g.props), presets.axis_value(preset, "y", g.props)
        if x is not None and y is not None and all(f.satisfied(x, y) for f, _ in formulas):
            out.append(g)
    return out
