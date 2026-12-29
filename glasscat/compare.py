"""近い硝材の検索と、硝材の比較の画面"""
from PyQt5 import QtCore, QtGui, QtWidgets

from . import search
from .dialogs import fmt, parse
from .fields import label, ordered_keys

Qt = QtCore.Qt
LIST_KEYS = ["nd", "vd", "P_g_F", "dndT_rel_HeNe_40_60", "density", "cte_-30_70", "lambda80", "lambda70", "HK", "FA", "Tg"]
MAIN = ["nd", "vd", "ne", "ve", "P_g_F", "dev_P_g_F", "density", "lambda80", "lambda70", "lambda5", "tau10_400", "cte_-30_70",
        "cte_100_300", "dndT_rel_HeNe_20_40", "dndT_rel_HeNe_40_60", "HK", "FA", "E", "Tg", "At", "k_thermal", "cp", "stress_opt"]
MAX_COMPARE = 8
SHORT = {"dndT_rel_HeNe_40_60": "dn/dT He-Ne\n40～60℃", "cte_-30_70": "線膨張係数\n-30～70℃", "lambda80": "着色度\nλ80", "lambda70": "着色度\nλ70",
         "HK": "硬度 HK", "FA": "摩耗度 FA"}


def diff_text(v, base):
    """"1.5168 (+0.0002)" の形。基準か値が無ければ差は付けない"""
    if v is None:
        return ""
    if base is None:
        return fmt(v)
    d = ("%+.6f" % (v - base)).rstrip("0").rstrip(".")
    return "%s (%s)" % (fmt(v), "0" if d in ("+0", "-0") else d)


class Num(QtWidgets.QTableWidgetItem):
    """表示は文字、並べ替えは数値。値の無いものは最後"""

    def __init__(self, text, value):
        super(Num, self).__init__(text)
        self.value = float("inf") if value is None else value

    def __lt__(self, other):
        return self.value < getattr(other, "value", float("inf"))


def _table(heads=()):
    t = QtWidgets.QTableWidget(0, len(heads))
    t.setHorizontalHeaderLabels(list(heads))
    t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.verticalHeader().setDefaultSectionSize(22)
    return t


class CompareTable(QtWidgets.QWidget):
    """特性を縦、硝材を横に並べる表。先頭の硝材との差を括弧で示す"""

    def __init__(self):
        super(CompareTable, self).__init__()
        self.glasses = []
        self.all = QtWidgets.QCheckBox("全ての特性を表示")
        self.all.toggled.connect(lambda _: self.show_glasses(self.glasses))
        self.head = QtWidgets.QLabel()
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.head, 1)
        h.addWidget(self.all)
        self.table = _table()
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addLayout(h)
        v.addWidget(self.table, 1)

    def show_glasses(self, glasses):
        self.glasses = gs = list(glasses)
        have = {k for g in gs for k in g.props}
        keys = ordered_keys(have) if self.all.isChecked() else [k for k in MAIN if k in have]
        self.head.setText("括弧内は %s との差" % gs[0].name if len(gs) > 1 else "")
        t = self.table
        t.setColumnCount(len(gs) + 1)
        t.setHorizontalHeaderLabels(["特性"] + ["%s\n%s" % (g.name, g.maker) for g in gs])
        t.setRowCount(len(keys))
        for r, k in enumerate(keys):
            t.setItem(r, 0, QtWidgets.QTableWidgetItem(label(k)))
            for c, g in enumerate(gs):
                it = QtWidgets.QTableWidgetItem(diff_text(g.props.get(k), gs[0].props.get(k) if c else None))
                if k in g.calc:
                    it.setForeground(QtGui.QColor("#0070C0"))
                    it.setToolTip("推定値")
                t.setItem(r, c + 1, it)
        t.resizeColumnsToContents()


class CompareDialog(QtWidgets.QDialog):
    def __init__(self, parent, glasses):
        super(CompareDialog, self).__init__(parent)
        self.setWindowTitle("硝材の比較")
        self.resize(900, 620)
        self.body = CompareTable()
        self.body.show_glasses(glasses)
        QtWidgets.QVBoxLayout(self).addWidget(self.body)


class SimilarDialog(QtWidgets.QDialog):
    """近い硝材の一覧。開いたままグラフを操作できる"""

    def __init__(self, main, target):
        super(SimilarDialog, self).__init__(main)
        self.main, self.target = main, target
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(1180, 720)
        saved = main.db.get_setting("near") or {}
        self.tol = {}
        h = QtWidgets.QHBoxLayout()
        h.addWidget(QtWidgets.QLabel("許容差:"))
        for k, t in zip(search.NEAR_KEYS, ("nd ±", "νd ±", "θgF ±")):
            e = self.tol[k] = QtWidgets.QLineEdit(fmt(saved.get(k, search.TOLERANCE[k])))
            e.setFixedWidth(64)
            e.setToolTip("この差を1として近さを計算する。空欄にするとその特性を使わない")
            e.editingFinished.connect(self.refresh)
            h.addWidget(QtWidgets.QLabel(t))
            h.addWidget(e)
        self.within = QtWidgets.QCheckBox("許容差以内だけ")
        self.old = QtWidgets.QCheckBox("廃止品・受注品も含める")
        self.maker = QtWidgets.QComboBox()
        self.maker.addItem("全メーカー", None)
        self.maker.addItem("他社だけ", "other")
        for m in sorted({g.maker for g in main.glasses}):
            self.maker.addItem(m, m)
        for c in (self.within, self.old):
            c.toggled.connect(self.refresh)
            h.addWidget(c)
        self.maker.currentIndexChanged.connect(self.refresh)
        h.addWidget(self.maker)
        h.addStretch(1)
        b = QtWidgets.QPushButton("CSVで保存")
        b.clicked.connect(self.save_csv)
        b.setAutoDefault(False)  # 許容差の欄でEnterを押しても動かないように
        h.addWidget(b)
        self.btn_close = QtWidgets.QPushButton("閉じる")
        self.btn_close.setAutoDefault(False)
        self.btn_close.clicked.connect(self.reject)
        h.addWidget(self.btn_close)
        self.info = QtWidgets.QLabel()
        self.info.setWordWrap(True)
        self.heads = ["近さ", "メーカー", "硝材", "低Tg", "分類", "同等品"] + [label(k) for k in LIST_KEYS]
        t = self.table = _table(self.heads[:6] + [SHORT.get(k, label(k)) for k in LIST_KEYS])
        for c, x in enumerate(self.heads):
            t.horizontalHeaderItem(c).setToolTip(x)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        t.horizontalHeaderItem(5).setToolTip("HOYAなどの対応表の記載。○=同等品、△=括弧付き（近い品）")
        t.itemSelectionChanged.connect(self.compare)
        t.doubleClicked.connect(lambda i: self.main.show_glass(self.glass_at(i.row())))
        self.body = CompareTable()
        sp = QtWidgets.QSplitter(Qt.Vertical)
        sp.addWidget(t)
        sp.addWidget(self.body)
        sp.setSizes([400, 260])
        v = QtWidgets.QVBoxLayout(self)
        v.addLayout(h)
        v.addWidget(self.info)
        v.addWidget(sp, 1)
        self.refresh()

    def set_target(self, g):
        self.target = g
        self.refresh()

    def refresh(self, *_):
        g, tol, bad = self.target, {}, False
        self.setWindowTitle("%s（%s）に近い硝材" % (g.name, g.maker))
        for k, e in self.tol.items():
            try:
                tol[k] = parse(e.text())
                if tol[k] is not None and tol[k] <= 0:
                    raise ValueError
                e.setStyleSheet("")
            except ValueError:
                e.setStyleSheet("background:#F8CBAD")
                bad = True
        if bad:
            self.info.setText("許容差は正の数で入力してください（空欄にするとその特性を使いません）")
            return
        self.main.db.set_setting("near", tol)
        m = self.maker.currentData()
        makers = None if m is None else {x.maker for x in self.main.glasses} - {g.maker} if m == "other" else {m}
        found = search.similar(g, self.main.glasses, tol, self.within.isChecked(), makers, self.old.isChecked())
        self.rows = [(0.0, g)] + found[:100]
        self.by = {x.id: x for _, x in self.rows}
        text = "%d件%s。近い順。先頭（黄色）が基準、括弧内は基準との差、青字は推定値。" % (
            len(found), "のうち近い100件を表示" if len(found) > 100 else "")
        lack = [t for k, t in zip(search.NEAR_KEYS, ("nd", "νd", "θgF")) if tol[k] and g.props.get(k) is None]
        if lack:
            text += " 基準の硝材に値が無いため %s は使っていません。" % "・".join(lack)
        self.info.setText(text + " 行を選ぶ（Ctrlで複数）と下に並べて比較、ダブルクリックでグラフに表示")
        t = self.table
        t.blockSignals(True)
        t.setSortingEnabled(False)
        t.setRowCount(len(self.rows))
        for r, (score, x) in enumerate(self.rows):
            items = [Num("基準" if x is g else "%.2f" % score, -1 if x is g else score)] + [QtWidgets.QTableWidgetItem(q) for q in (
                x.maker, x.name, "○" if x.low_tg else "", x.status, "" if x is g else search.equivalent(g, x))]
            for k in LIST_KEYS:
                v = x.props.get(k)
                it = Num(diff_text(v, None if x is g else g.props.get(k)), v)
                if k in x.calc:
                    it.setForeground(QtGui.QColor("#0070C0"))
                    it.setToolTip("推定値")
                items.append(it)
            items[0].setData(Qt.UserRole, x.id)
            for c, it in enumerate(items):
                if x is g:
                    it.setBackground(QtGui.QColor("#FFF2CC"))
                t.setItem(r, c, it)
        t.setSortingEnabled(True)
        t.sortByColumn(0, Qt.AscendingOrder)
        t.resizeColumnsToContents()
        for c in range(6, len(self.heads)):
            t.setColumnWidth(c, min(t.columnWidth(c), 170))
        t.clearSelection()
        t.blockSignals(False)
        self.compare()
        self.main.plot.set_pinned([x.id for _, x in self.rows[1:11]])

    def glass_at(self, r):
        return self.by[self.table.item(r, 0).data(Qt.UserRole)]

    def compare(self):
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        gs = [x for x in map(self.glass_at, rows) if x is not self.target] or [x for _, x in self.rows[1:4]]
        self.body.show_glasses([self.target] + gs[:MAX_COMPARE - 1])

    def save_csv(self):
        g = self.target
        path = self.main.ask_csv("%sに近い硝材.csv" % g.name)
        if path:
            heads = self.heads[:6] + [t for k in LIST_KEYS for t in (label(k), "差")]
            self.main._write_csv(path, [heads] + [
                ["基準" if x is g else "%.3f" % s, x.maker, x.name, "Yes" if x.low_tg else "No", x.status, "" if x is g else search.equivalent(g, x)] + [
                    q for k in LIST_KEYS for q in (fmt(x.props.get(k)), "" if x is g or None in (x.props.get(k), g.props.get(k))
                                                   else fmt(round(x.props[k] - g.props[k], 8)))] for s, x in self.rows])

    def reject(self):  # ×ボタン・Esc・「閉じる」のどれでもここを通る（ここからclose()を呼ぶと閉じなくなる）
        self.main.similar = None
        self.main.plot.set_pinned([])
        super(SimilarDialog, self).reject()
