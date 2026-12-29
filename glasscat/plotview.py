"""グラフ描画（matplotlib埋め込み）。ホバー・クリック選択・ラベルのドラッグ移動"""
import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MultipleLocator
from PyQt5 import QtCore, QtWidgets

from . import lines, presets
from .fields import label, name_key

NO_DATA = "#FFFFFF"
MARKERS = {"HOYA": "D", "OHARA": "o", "CDGM": "^", "HIKARI": "v", "SUMITA": "p", "SCHOTT": "h"}
SYMBOLS = {"HOYA": "◇", "OHARA": "○", "CDGM": "△", "HIKARI": "▽", "SUMITA": "⬠", "SCHOTT": "⬡"}


def marker_of(g):
    return MARKERS.get(g.maker, "s")


def axis_label(p, axis):
    return ("1/" if p[axis + "_inv"] else "") + label(p[axis])


class PlotView(QtWidgets.QWidget):
    glassClicked = QtCore.pyqtSignal(object)
    offsetsChanged = QtCore.pyqtSignal()
    labelsChanged = QtCore.pyqtSignal(int, int)  # 表示中のラベル数, 範囲内の硝材数

    def __init__(self, parent=None):
        super(PlotView, self).__init__(parent)
        self.fig = Figure()
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.toolbar)
        lay.addWidget(self.canvas, 1)
        self.ax = None
        self.preset, self.points, self.texts = None, [], {}
        self.xy = np.empty((0, 2))
        self.selected = None
        self._drag = self._sel_art = self._pin_art = self._tip = None
        self.label_mode = "auto"  # auto: 重なるものを隠す / all: すべて / sel: 選択中と近い硝材だけ
        self.pinned, self._moved = [], set()
        self._timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self._timer.timeout.connect(self._relabel)
        c = self.canvas
        c.mpl_connect("motion_notify_event", self._move)
        c.mpl_connect("button_press_event", self._press)
        c.mpl_connect("button_release_event", self._release)
        c.mpl_connect("resize_event", self._resized)

    # ---- 描画
    def draw_map(self, glasses, preset, keep_view=False):
        """プロットして、値が無く描けなかった硝材のリストを返す"""
        view = (self.ax.get_xlim(), self.ax.get_ylim()) if keep_view and self.ax is not None else None
        self.preset = p = preset
        self.fig.clear()
        self.ax = ax = self.fig.add_subplot(111)
        self.points, missing = [], []
        batches = {}
        for g in glasses:
            x, y = presets.axis_value(p, "x", g.props), presets.axis_value(p, "y", g.props)
            if x is None or y is None:
                missing.append(g)
                continue
            col = presets.color_of(p, g.props)
            self.points.append((g, x, y, col))
            batches.setdefault((marker_of(g), col, g.low_tg), []).append((x, y))
        self.xy = np.array([(q[1], q[2]) for q in self.points]) if self.points else np.empty((0, 2))
        for (mk, col, low), pts in batches.items():
            a = np.array(pts)
            hollow = low or col is None
            ax.plot(a[:, 0], a[:, 1], ls="none", marker=mk, ms=7 if low else 5, zorder=3,
                    mfc="none" if hollow else col, mec=(col or "#333333") if hollow else "none", mew=1.0)
        self._axes(ax, p)
        if view:
            ax.set_xlim(view[0])
            ax.set_ylim(view[1])
        if p["normal_line"]:
            a, b = presets.normal_line(p)
            xs = np.array(sorted(ax.get_xlim()))
            if p["x"] == "vd" and p["y"] == "P_g_F" and not p["x_inv"] and not p["y_inv"]:
                ax.plot(xs, a * xs + b, color="#4F81BD", lw=1, zorder=2, scalex=False, scaley=False)
        self._draw_lines()
        self._layout()
        self._labels()
        self._tip = ax.annotate("", (0, 0), xytext=(12, 12), textcoords="offset points", fontsize=9, zorder=20,
                                bbox=dict(boxstyle="round", fc="#FFFFE1", ec="#808080"), visible=False, annotation_clip=False)
        self._pin_art, = ax.plot([], [], ls="none", marker="o", ms=13, mfc="none", mec="#FF8C00", mew=1.6, zorder=8)
        self._sel_art, = ax.plot([], [], ls="none", marker="o", ms=17, mfc="none", mec="#D0006F", mew=2, zorder=9)
        self._mark_selected()
        self._mark_pinned()
        self.update_labels()
        for ev in ("xlim_changed", "ylim_changed"):  # 拡大・移動したらラベルを選び直す
            ax.callbacks.connect(ev, lambda _: self._timer.start())
        self.canvas.draw_idle()
        self.toolbar.update()
        self.toolbar.push_current()
        return missing

    def _axes(self, ax, p):
        for axis, setlim, axobj in (("x", ax.set_xlim, ax.xaxis), ("y", ax.set_ylim, ax.yaxis)):
            lo, hi = p[axis + "_range"]
            if lo is None or hi is None:
                i = 0 if axis == "x" else 1
                v = self.xy[:, i] if len(self.xy) else np.array([0.0, 1.0])
                m = (v.max() - v.min()) * 0.04 or 1.0
                lo, hi = v.min() - m if lo is None else lo, v.max() + m if hi is None else hi
            setlim((hi, lo) if axis == "x" and p["x_rev"] else (lo, hi))
            major, minor = p[axis + "_step"]
            span = abs(hi - lo)
            if major and span / major <= 200:
                axobj.set_major_locator(MultipleLocator(major))
            if minor and span / minor <= 900:
                axobj.set_minor_locator(MultipleLocator(minor))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: "%.6g" % round(v, 9)))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: "%.6g" % round(v, 9)))
        ax.set_axisbelow(True)
        ax.grid(True, which="major", color="#A6A6A6", lw=0.7)
        ax.grid(True, which="minor", color="#E3E3E3", lw=0.4)
        if p["y_right"]:
            ax.yaxis.tick_right()
            ax.yaxis.set_label_position("right")
        ax.tick_params(which="both", length=0, labelsize=9)
        ax.set_xlabel(axis_label(p, "x"))
        ax.set_ylabel(axis_label(p, "y"))

    # ---- 式で指定した線
    def _draw_lines(self):
        self.lines = []
        for f, col in lines.parse_all(self.preset):
            art, = self.ax.plot([], [], color=col, lw=1.6, zorder=4, label=f.text, scalex=False, scaley=False)
            self.lines.append((f, art))
        if not self.lines:
            return
        self._update_lines()
        for ev in ("xlim_changed", "ylim_changed"):
            self.ax.callbacks.connect(ev, self._update_lines)
        # 凡例は点の少ない隅に置く
        q = self.ax.transAxes.inverted().transform(self.ax.transData.transform(self.xy)) if len(self.xy) else self.xy
        corner = {"upper left": (0, .75), "upper right": (.6, .75), "lower left": (0, 0), "lower right": (.6, 0)}
        loc = min(corner, key=lambda c: int(((q >= corner[c]) & (q <= (corner[c][0] + .4, corner[c][1] + .25))).all(axis=1).sum()))
        self.ax.legend(handles=[a for _, a in self.lines], loc=loc, fontsize=9, framealpha=.9).set_zorder(8)

    def _update_lines(self, *_):
        """拡大・移動に合わせて、見えている範囲の線を引き直す"""
        for f, art in self.lines:
            xs, ys = [], []
            for x, y in f.curves(self.ax):
                xs += list(x) + [np.nan]
                ys += list(y) + [np.nan]
            art.set_data(xs, ys)

    def _layout(self):
        w, h = self.fig.get_size_inches()
        big, small = min(0.75 / max(w, 1), .3), min(0.15 / max(w, 1), .1)
        right = self.preset and self.preset["y_right"]
        self.fig.subplots_adjust(left=small if right else big, right=1 - (big if right else small),
                                 bottom=min(0.55 / max(h, 1), .3), top=1 - min(0.12 / max(h, 1), .1))

    def _off_pt(self, frac):
        """Excelのラベル移動量（グラフ全体に対する比率、下が正） → ポイント"""
        w, h = self.fig.get_size_inches() * 72
        return 5 + frac[0] * w, -frac[1] * h

    def _labels(self):
        p, self.texts, self.keys = self.preset, {}, {}
        if not p["labels"]:
            return
        for g, x, y, _ in self.points:
            k = name_key(g.name)
            if k in self.texts:  # 別メーカーの同名硝材
                k = g.maker + ":" + k
            self.keys[g.id] = k
            t = self.ax.annotate(
                g.name, (x, y), xytext=self._off_pt(p["offsets"].get(k, (0, 0))), textcoords="offset points",
                fontsize=p["font_size"], rotation=p["label_angle"], color="red" if g.low_tg else "black",
                va="center", ha="left", zorder=5, annotation_clip=True, clip_on=True,
                fontstyle="italic" if g.source == "user" else "normal",
                arrowprops=dict(arrowstyle="-", color="#8C8C8C", lw=0.6, shrinkA=0, shrinkB=2))
            t.key, t.glass, t.box = k, g, None
            self.texts[k] = t
            self._leader(t)

    @staticmethod
    def _leader(t):
        dx, dy = t.xyann
        t.arrow_patch.set_visible(not (-2 <= dx <= 12 and abs(dy) < 8))

    def _resized(self, _):
        if self.ax is None or self.preset is None:
            return
        self._layout()
        for k, t in self.texts.items():
            t.xyann = self._off_pt(self.preset["offsets"].get(k, (0, 0)))
            self._leader(t)
        self._timer.start()

    # ---- ラベルの間引き
    def _relabel(self):
        if self._drag is None and self.ax is not None:
            self._layout()  # ツールバーの「ホーム」は、余白まで昔の画面サイズのものに戻してしまう
            self.update_labels()
            self.canvas.draw_idle()

    def _box(self, t):
        """文字の矩形を、ラベルの基準点からの相対位置（画素）で返す。文字の計測は遅いので覚えておく"""
        if t.box is None or t.box[0] != self.fig.dpi:
            t.set_visible(True)  # 非表示のままでは大きさを測れない
            b = _text_box(t, self.canvas.get_renderer())
            k = self.fig.dpi / 72.0
            ax, ay = self.ax.transData.transform(t.xy) + np.array(t.xyann) * k
            t.box = (self.fig.dpi, b.x0 - ax, b.y0 - ay, b.x1 - ax, b.y1 - ay)
        return t.box[1:]

    def update_labels(self):
        """表示方法に応じて、見えている範囲のラベルを出し入れする。保存済みの位置は変えない"""
        if self.ax is None or not self.texts:
            self.labelsChanged.emit(0, 0)
            return
        k, area, pins = self.fig.dpi / 72.0, self.ax.bbox, set(self.pinned)
        pos = self.ax.transData.transform(self.xy)
        inside = (pos[:, 0] >= area.x0) & (pos[:, 0] <= area.x1) & (pos[:, 1] >= area.y0) & (pos[:, 1] <= area.y1)

        def rank(i):  # 残す優先順: 選択中 → 手で動かした → 近い硝材 → ユーザー定義 → 登録順
            g = self.points[i][0]
            return (g.id != self.selected, self.keys[g.id] not in self._moved, g.id not in pins, g.source != "user", i)
        shown, r = 0, 3 * k
        dots = np.column_stack([pos - r, pos + r])
        placed, n = np.empty((len(pos), 4)), 0

        def hits(b, q):
            return bool(((q[:, 0] < b[2]) & (q[:, 2] > b[0]) & (q[:, 1] < b[3]) & (q[:, 3] > b[1])).any())
        for i in sorted(range(len(pos)), key=rank):
            g = self.points[i][0]
            t = self.texts[self.keys[g.id]]
            base = self._off_pt(self.preset["offsets"].get(t.key, (0, 0)))
            must = g.id == self.selected or g.id in pins or t.key in self._moved
            if not inside[i] or self.label_mode == "all" or (self.label_mode == "sel" and g.id != self.selected and g.id not in pins):
                t.xyann = base
                t.set_visible(self.label_mode != "sel" or g.id == self.selected or g.id in pins)
                shown += bool(inside[i] and t.get_visible())
                self._leader(t)
                continue
            x0, y0, x1, y1 = self._box(t)
            cand = [base]
            if not self.preset["label_angle"]:  # 元の位置が塞がっていれば、点の右・左・上・下を試す
                w, h = (x1 - x0) / k, (y1 - y0) / k
                cand += [(5, 0), (-5 - w, 0), (-w / 2, h / 2 + 4), (-w / 2, -h / 2 - 4)]
                if g.id in pins or g.id == self.selected:  # 必ず出すので、同じ位置に集まる硝材は周りに散らす
                    for rad in (18, 30, 44, 60, 80, 100):
                        for a in np.linspace(0, 2 * np.pi, 16, False):
                            cand.append((rad * np.cos(a) - (w if np.cos(a) < 0 else 0), rad * np.sin(a)))
            best = None
            for c in cand:
                ax, ay = pos[i][0] + c[0] * k, pos[i][1] + c[1] * k
                b = (ax + x0, ay + y0, ax + x1, ay + y1)
                if b[0] < area.x0 or b[2] > area.x1 or b[1] < area.y0 or b[3] > area.y1 or hits(b, placed[:n]):
                    continue
                good = not hits(b, dots)
                if best is None or good:
                    best = (c, b)
                if good:
                    break
            if best is None and must:
                best = (base, None)
            t.set_visible(best is not None)
            if best:
                t.xyann = best[0]
                self._leader(t)
                shown += 1
                if best[1]:
                    placed[n] = best[1]
                    n += 1
        self.labelsChanged.emit(shown, int(inside.sum()))

    def set_label_mode(self, mode):
        self.label_mode = mode
        self._relabel()

    def set_pinned(self, ids):
        """印を付ける硝材（近い硝材の検索結果）"""
        self.pinned = list(ids)
        self._mark_pinned()
        self._relabel()

    def _mark_pinned(self):
        if self._pin_art is not None:
            pins = set(self.pinned)
            q = [(x, y) for g, x, y, _ in self.points if g.id in pins]
            self._pin_art.set_data([a for a, _ in q], [b for _, b in q])

    # ---- 選択
    def select(self, g, center=False):
        self.selected = g.id if g is not None else None
        pt = self._mark_selected()
        if pt and center:
            (x0, x1), (y0, y1) = self.ax.get_xlim(), self.ax.get_ylim()
            if not min(x0, x1) <= pt[0] <= max(x0, x1):
                self.ax.set_xlim(pt[0] - (x1 - x0) / 2, pt[0] + (x1 - x0) / 2)
            if not min(y0, y1) <= pt[1] <= max(y0, y1):
                self.ax.set_ylim(pt[1] - (y1 - y0) / 2, pt[1] + (y1 - y0) / 2)
        if self.label_mode != "all":
            self.update_labels()
        self.canvas.draw_idle()
        return pt is not None

    def _mark_selected(self):
        for g, x, y, _ in self.points:
            if g.id == self.selected and self.selected is not None:
                self._sel_art.set_data([x], [y])
                return x, y
        if self._sel_art is not None:
            self._sel_art.set_data([], [])
        return None

    def _nearest(self, ev, radius=9):
        if not len(self.xy) or ev.inaxes is not self.ax:
            return None
        d = np.hypot(*(self.ax.transData.transform(self.xy) - (ev.x, ev.y)).T)
        i = int(d.argmin())
        return self.points[i] if d[i] <= radius else None

    def _same_place(self, x, y):
        """画面上でほぼ同じ位置（3画素以内）にある硝材"""
        d = np.hypot(*(self.ax.transData.transform(self.xy) - self.ax.transData.transform((x, y))).T)
        return [q[0] for q, v in zip(self.points, d) if v < 3]

    def _pick(self, hit):
        """クリックで選ぶ硝材。同じ位置に複数あるときは、クリックのたびに次へ切り替える"""
        gs = self._same_place(hit[1], hit[2])
        ids = [g.id for g in gs]
        return gs[(ids.index(self.selected) + 1) % len(gs)] if self.selected in ids else hit[0]

    def _text_at(self, ev):
        r = self.canvas.get_renderer()
        for t in sorted(reversed(list(self.texts.values())), key=lambda t: t.glass.id != self.selected):  # 選択中の硝材を優先
            if t.get_visible() and self.ax.bbox.contains(*self.ax.transData.transform(t.xy)):
                b = _text_box(t, r)
                if b.x0 <= ev.x <= b.x1 and b.y0 <= ev.y <= b.y1:
                    return t
        return None

    def _press(self, ev):
        if ev.button != 1 or self.toolbar.mode or ev.inaxes is not self.ax:
            return
        hit = self._nearest(ev, 6)
        t = self._text_at(ev)
        if t is not None:  # 点とラベルが重なる場所では、動かせばラベル、動かさなければ点の操作とみなす
            self._drag = (t, ev.x, ev.y, t.xyann, None, self._pick(hit) if hit else t.glass)
            return
        hit = hit or self._nearest(ev)
        if hit:
            g = self._pick(hit)
            self.select(g)
            self.glassClicked.emit(g)

    def _move(self, ev):
        if self._drag:
            t, x0, y0, (ox, oy), bg, g = self._drag
            if bg is None:
                if abs(ev.x - x0) + abs(ev.y - y0) < 4:
                    return
                self._tip.set_visible(False)
                t.set_visible(False)
                self.canvas.draw()
                bg = self.canvas.copy_from_bbox(self.fig.bbox)
                t.set_visible(True)
                self._drag = (t, x0, y0, (ox, oy), bg, g)
            k = 72.0 / self.fig.dpi
            t.xyann = (ox + (ev.x - x0) * k, oy + (ev.y - y0) * k)
            self._leader(t)
            self.canvas.restore_region(bg)
            self.ax.draw_artist(t)
            self.canvas.blit(self.fig.bbox)
            return
        if self._tip is None or self.toolbar.mode:
            return
        hit = self._nearest(ev)
        if hit:
            g, x, y, _ = hit
            p = self.preset
            lines = ["%s  (%s%s)" % (g.name, g.maker, "・ユーザー定義" if g.source == "user" else "")]
            for k in dict.fromkeys(["nd", "vd", p["x"], p["y"], p["color"], p["color2"]]):
                if k and g.props.get(k) is not None:
                    lines.append("%s = %g%s" % (label(k), g.props[k], " (推定)" if k in g.calc else ""))
            same = [q.name for q in self._same_place(x, y) if q is not g]
            if same:
                lines.append("ほぼ同じ位置（クリックで順に選択）: " + ", ".join(same[:6]) + (" ほか%d" % (len(same) - 6) if len(same) > 6 else ""))
            text = "\n".join(lines)
            if not self._tip.get_visible() or self._tip.get_text() != text:
                self._tip.set_text(text)
                self._tip.xy = (x, y)
                left = ev.x > self.canvas.width() * self.canvas.devicePixelRatioF() * 0.65
                low = ev.y > self.canvas.height() * self.canvas.devicePixelRatioF() * 0.75
                self._tip.xyann = (-14 if left else 14, -14 if low else 14)
                self._tip.set_ha("right" if left else "left")
                self._tip.set_va("top" if low else "bottom")
                self._tip.set_visible(True)
                self.canvas.draw_idle()
        elif self._tip.get_visible():
            self._tip.set_visible(False)
            self.canvas.draw_idle()

    def _release(self, ev):
        if not self._drag:
            return
        t, _, _, _, bg, g = self._drag
        self._drag = None
        if bg is None:  # 動かしていなければクリック＝選択
            self.select(g)
            self.glassClicked.emit(g)
        else:
            self._store(t)
            self._moved.add(t.key)
            self.offsetsChanged.emit()
            self.update_labels()
        self.canvas.draw_idle()

    def _store(self, t):
        w, h = self.fig.get_size_inches() * 72
        self.preset["offsets"][t.key] = [(t.xyann[0] - 5) / w, -t.xyann[1] / h]

    # ---- ラベル自動配置
    def arrange_labels(self):
        """表示範囲内のラベルを、点や他のラベルと重ならない近くの位置へ順に置く"""
        k = self.fig.dpi / 72.0
        area = self.ax.bbox
        pos = self.ax.transData.transform(self.xy) if len(self.xy) else np.empty((0, 2))
        inside = [i for i in range(len(pos)) if area.contains(*pos[i])]
        dots = np.array([[pos[i][0] - 4 * k, pos[i][1] - 4 * k, pos[i][0] + 4 * k, pos[i][1] + 4 * k] for i in inside])
        placed = np.empty((0, 4))
        cand = [(5, 0)]
        for rad in (9, 15, 22, 30, 40, 52, 66):
            cand += [(rad * np.cos(a), rad * np.sin(a)) for a in np.linspace(0, 2 * np.pi, 12 if rad < 30 else 20, False)]

        def over(b, rects):
            if not len(rects):
                return 0.0
            w = np.minimum(b[2], rects[:, 2]) - np.maximum(b[0], rects[:, 0])
            h = np.minimum(b[3], rects[:, 3]) - np.maximum(b[1], rects[:, 1])
            return float((np.clip(w, 0, None) * np.clip(h, 0, None)).sum())

        # 混み合っている点から先に置く
        def crowd(i):
            return -int((np.hypot(*(pos - pos[i]).T) < 45 * k).sum())
        for i in sorted(inside, key=crowd):
            t = self.texts.get(self.keys.get(self.points[i][0].id))
            if t is None:
                continue
            bb = self._box(t)
            w, h = bb[2] - bb[0], bb[3] - bb[1]
            best = None
            for n, (dx, dy) in enumerate(cand):
                ox = dx if dx >= 0 else dx - w / k  # 左側に置くときは文字幅ぶん寄せる
                x0, y0 = pos[i][0] + ox * k, pos[i][1] + dy * k - h / 2
                b = (x0, y0, x0 + w, y0 + h)
                cost = over(b, placed) * 3 + over(b, dots) + n * 0.4 * k
                if b[0] < area.x0 or b[2] > area.x1 or b[1] < area.y0 or b[3] > area.y1:
                    cost += 1e5
                if best is None or cost < best[0]:
                    best = (cost, (ox, dy), b)
                if cost <= n * 0.4 * k:
                    break
            t.xyann = best[1]
            placed = np.vstack([placed, best[2]])
            self._leader(t)
            self._store(t)
        self.update_labels()
        self.offsetsChanged.emit()
        self.canvas.draw_idle()


def _text_box(t, r):
    """引き出し線を除いた文字だけの矩形"""
    from matplotlib.text import Text
    t.update_positions(r)
    return Text.get_window_extent(t, r)
