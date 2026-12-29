"""メインウィンドウ"""
import copy
import csv
import os
import sys
import traceback

import matplotlib
from PyQt5 import QtCore, QtGui, QtWidgets

from . import lines, presets, search
from .compare import MAX_COMPARE, CompareDialog, SimilarDialog
from .db import Database, hidden_by_rule, name_key
from .dialogs import GlassDialog, HistoryDialog, ImportDialog, fmt, make_searchable, parse
from .fields import MAIN_KEYS, label, ordered_keys
from .plotview import SYMBOLS, PlotView

Qt = QtCore.Qt
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "glass_catalog.db")
LINKS = [
    ("HOYA データダウンロード（Excel / AGF）", "https://www.hoya-opticalworld.com/english/datadownload/"),
    ("OHARA Glass Catalog（Excel / AGF）", "https://oharacorp.com/glass-catalog/"),
    ("CDGM（Excel / ZEMAX）", "https://www.cdgmgd.com/?language=zh_US"),
    ("SCHOTT（Excel）", "https://www.schott.com/en-gb/products/optical-glass-p1000267/downloads"),
    ("SUMITA（Excel / Zemax）", "https://www.sumita-opt.co.jp/en/download/"),
    ("HIKARI（ニコン、AGF）", "https://www.nikon.com/business/components/downloads/"),
]
VIS = [("auto", "自動"), ("show", "常に表示"), ("hide", "非表示")]
TABLE_KEYS = ["nd", "vd", "P_g_F", "density", "lambda80", "lambda70", "cte_-30_70", "dndT_rel_HeNe_40_60", "HK", "FA", "Tg", "At"]


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, db_path=DB_PATH):
        super(MainWindow, self).__init__()
        self.db = Database(db_path)
        self.setWindowTitle("光学ガラスマップ")
        self.resize(1500, 920)
        self._busy = True
        base = self.db.get_setting("presets_excel") or [[n, p] for n, p in presets.defaults()]
        self.excel = {n: p for n, p in base}
        self.presets = {n: p for n, p in (self.db.get_setting("presets") or copy.deepcopy(base))}
        self.plot = PlotView()
        self.plot.glassClicked.connect(self.show_detail)
        self.plot.offsetsChanged.connect(self.save_presets)
        self.plot.label_mode = self.db.get_setting("label_mode", "auto")
        self.label_info = QtWidgets.QLabel()
        self.statusBar().addPermanentWidget(self.label_info)
        self.plot.labelsChanged.connect(self.show_label_count)
        self.similar = None
        self._build_settings()
        self._build_detail()
        self._build_table()
        self._build_menu()
        tabs = self.tabs = QtWidgets.QTabWidget()
        tabs.addTab(self.plot, "グラフ")
        tabs.addTab(self.table_page, "硝材データ")
        self.setCentralWidget(tabs)
        self.resizeDocks([self.dock_set, self.dock_det], [395, 290], Qt.Horizontal)
        self.reload_glasses()
        last = self.db.get_setting("last_preset")
        self.preset_box.addItems(list(self.presets))
        self.preset_box.setCurrentText(last if last in self.presets else list(self.presets)[0])
        self._busy = False
        self.load_preset()

    # ================================================================ 画面構築
    def _build_settings(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        self.preset_box = QtWidgets.QComboBox()
        self.preset_box.setStyleSheet("font-weight:bold")
        self.preset_box.currentIndexChanged.connect(self.load_preset)
        v.addWidget(self.preset_box)
        h = QtWidgets.QHBoxLayout()
        for text, fn, tip in (("別名で保存", self.preset_save_as, "いまの設定を新しいグラフとして保存"),
                              ("初期値に戻す", self.preset_reset, "Excel版の設定とラベル位置に戻す（入力した式は残る）"),
                              ("削除", self.preset_delete, "追加したグラフ設定を削除")):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            h.addWidget(b)
        v.addLayout(h)

        box = QtWidgets.QGroupBox("軸")
        g = QtWidgets.QGridLayout(box)
        self.key_cb, self.inv, self.rng = {}, {}, {}
        row = 0
        for a, t in (("x", "横軸"), ("y", "縦軸")):
            cb = self.key_cb[a] = self._key_combo()
            self.inv[a] = QtWidgets.QCheckBox("逆数")
            self.inv[a].toggled.connect(self.apply_settings)
            g.addWidget(QtWidgets.QLabel(t), row, 0)
            g.addWidget(cb, row, 1, 1, 4)
            g.addWidget(self.inv[a], row, 5)
            for i, (n, tip) in enumerate((("下限", "空欄で自動"), ("上限", "空欄で自動"), ("主目盛", ""), ("補助", ""))):
                e = QtWidgets.QLineEdit()
                e.setPlaceholderText(n)
                e.setToolTip(n + (" " + tip if tip else ""))
                e.setFixedWidth(58)
                e.editingFinished.connect(self.apply_settings)
                self.rng[a, i] = e
                g.addWidget(e, row + 1, 1 + i)
            row += 2
        self.xrev = QtWidgets.QCheckBox("横軸を反転")
        self.yright = QtWidgets.QCheckBox("縦軸を右側に")
        for c, col in ((self.xrev, 1), (self.yright, 3)):
            c.toggled.connect(self.apply_settings)
            g.addWidget(c, row, col, 1, 2)
        v.addWidget(box)

        box = QtWidgets.QGroupBox("プロット色")
        g = QtWidgets.QGridLayout(box)
        self.key_cb["color"] = self._key_combo()
        self.key_cb["color2"] = self._key_combo(True)
        g.addWidget(QtWidgets.QLabel("特性"), 0, 0)
        g.addWidget(self.key_cb["color"], 0, 1, 1, 3)
        g.addWidget(QtWidgets.QLabel("併用"), 1, 0)
        g.addWidget(self.key_cb["color2"], 1, 1, 1, 3)
        self.key_cb["color2"].setToolTip("λ80とλ70のように、どちらかだけ値が入る特性を併用する（大きい方で判定）")
        self.bins = []
        for i in range(6):
            sw = QtWidgets.QLabel("● " + presets.COLOR_NAMES[i])
            sw.setStyleSheet("color:%s;font-weight:bold" % presets.COLORS[i])
            g.addWidget(sw, 2 + i, 0)
            pair = []
            for j, t in enumerate(("以上", "未満")):
                e = QtWidgets.QLineEdit()
                e.setPlaceholderText(t)
                e.editingFinished.connect(self.apply_settings)
                e.setMinimumWidth(50)
                g.addWidget(e, 2 + i, 1 + j)
                pair.append(e)
            self.bins.append(pair)
        g.addWidget(QtWidgets.QLabel("○ 黒枠はデータなし"), 8, 0, 1, 4)
        v.addWidget(box)

        box = QtWidgets.QGroupBox("ラベル")
        g = QtWidgets.QGridLayout(box)
        self.lab = QtWidgets.QCheckBox("硝材名を表示")
        self.lab.toggled.connect(self.apply_settings)
        self.angle = QtWidgets.QSpinBox(minimum=-90, maximum=90)
        self.fsize = QtWidgets.QSpinBox(minimum=4, maximum=24)
        for s in (self.angle, self.fsize):
            s.setKeyboardTracking(False)
            s.valueChanged.connect(self.apply_settings)
        auto = QtWidgets.QPushButton("重なりを自動調整")
        auto.setToolTip("いま見えている範囲のラベルを、重ならない位置に並べ直す。ラベルはドラッグでも動かせる")
        auto.clicked.connect(self.arrange)
        g.addWidget(self.lab, 0, 0, 1, 2)
        g.addWidget(auto, 0, 2, 1, 2)
        for i, (t, s) in enumerate((("角度", self.angle), ("文字サイズ", self.fsize))):
            g.addWidget(QtWidgets.QLabel(t), 1, 2 * i)
            g.addWidget(s, 1, 2 * i + 1)
        self.lab_mode = QtWidgets.QComboBox()
        for t, d in (("重なるラベルは隠す（拡大すると出る）", "auto"), ("すべて表示", "all"), ("選んだ硝材と近い硝材だけ", "sel")):
            self.lab_mode.addItem(t, d)
        self.lab_mode.setCurrentIndex(max(0, self.lab_mode.findData(self.plot.label_mode)))
        self.lab_mode.setToolTip("全グラフ共通の設定")
        self.lab_mode.currentIndexChanged.connect(self.label_mode_changed)
        g.addWidget(self.lab_mode, 2, 0, 1, 4)
        v.addWidget(box)

        box = QtWidgets.QGroupBox("特性の範囲で絞り込み（全グラフと一覧に共通）")
        g = QtWidgets.QVBoxLayout(box)
        self.cond_lay = QtWidgets.QVBoxLayout()
        self.cond_rows, self.filters = [], self.db.get_setting("filters") or []
        g.addLayout(self.cond_lay)
        b = QtWidgets.QPushButton("条件を追加")
        b.clicked.connect(lambda: self.add_cond_row(focus=True))
        g.addWidget(b)
        self.cond_msg = QtWidgets.QLabel()
        self.cond_msg.setWordWrap(True)
        g.addWidget(self.cond_msg)
        v.addWidget(box)

        box = QtWidgets.QGroupBox("式で線を引く（特許の条件式など）")
        g = QtWidgets.QVBoxLayout(box)
        self.line_lay = QtWidgets.QVBoxLayout()
        self.line_rows = []
        g.addLayout(self.line_lay)
        b = QtWidgets.QPushButton("式を追加")
        b.clicked.connect(lambda: self.add_line_row(focus=True))
        g.addWidget(b)
        self.line_filter = QtWidgets.QCheckBox("不等式を全て満たす硝材だけ表示")
        self.line_filter.toggled.connect(self.lines_changed)
        g.addWidget(self.line_filter)
        self.line_msg = QtWidgets.QLabel()
        self.line_msg.setWordWrap(True)
        g.addWidget(self.line_msg)
        v.addWidget(box)

        self.normal_box = QtWidgets.QGroupBox("正常分散直線（θgF-νd）", checkable=True)
        self.normal_box.toggled.connect(self.apply_settings)
        g = QtWidgets.QGridLayout(self.normal_box)
        self.normal = []
        for i in range(2):
            line = [QtWidgets.QLineEdit() for _ in range(3)]
            for j, (e, t) in enumerate(zip(line, ("硝種", "νd", "θgF"))):
                e.setPlaceholderText(t)
                e.editingFinished.connect(self.apply_settings)
                g.addWidget(e, i, j)
            self.normal.append(line)
        self.normal_eq = QtWidgets.QLabel()
        g.addWidget(self.normal_eq, 2, 0, 1, 3)
        v.addWidget(self.normal_box)

        box = QtWidgets.QGroupBox("表示する硝材")
        self.group_lay = QtWidgets.QGridLayout()
        g = QtWidgets.QVBoxLayout(box)
        g.addLayout(self.group_lay)
        self.group_cb = {}
        self.user_cb = QtWidgets.QCheckBox("ユーザー定義の硝材", checked=True)
        self.user_cb.toggled.connect(self.redraw)
        self.compat = QtWidgets.QCheckBox("コンパチ材はHOYAだけ表示")
        self.compat.toggled.connect(self.apply_settings)
        self.override = QtWidgets.QCheckBox("硝材ごとの表示設定を反映")
        self.override.setToolTip("「硝材データ」タブの「表示」列の設定。Excelのチャートで手動削除されていた硝材は「非表示」にしてある")
        self.override.toggled.connect(self.apply_settings)
        self.low_box = QtWidgets.QComboBox()
        for t, d in (("低Tg材: すべて", "all"), ("低Tg材のみ", "only"), ("低Tg材を除く", "exclude")):
            self.low_box.addItem(t, d)
        self.low_box.currentIndexChanged.connect(self.redraw)
        for c in (self.user_cb, self.compat, self.override, self.low_box):
            g.addWidget(c)
        v.addWidget(box)
        v.addStretch(1)
        sc = QtWidgets.QScrollArea()
        sc.setWidget(w)
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setMinimumWidth(385)
        d = QtWidgets.QDockWidget("グラフ設定")
        d.setWidget(sc)
        d.setFeatures(QtWidgets.QDockWidget.DockWidgetMovable | QtWidgets.QDockWidget.DockWidgetClosable)
        self.addDockWidget(Qt.LeftDockWidgetArea, d)
        self.dock_set = d

    # ---- 絞り込み条件の行
    def add_cond_row(self, d=None, focus=False):
        d = d or {"key": "nd", "lo": None, "hi": None, "on": True}
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 2)
        w.on = QtWidgets.QCheckBox(checked=d["on"])
        w.on.setToolTip("この条件を使う")
        w.key = QtWidgets.QComboBox()
        w.key.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        w.key.setMinimumContentsLength(14)
        make_searchable(w.key)
        for k in self.all_keys:
            w.key.addItem(label(k), k)
        if w.key.findData(d["key"]) < 0:
            w.key.addItem(label(d["key"]), d["key"])
        w.key.setCurrentIndex(w.key.findData(d["key"]))
        w.lo, w.hi = QtWidgets.QLineEdit(fmt(d["lo"])), QtWidgets.QLineEdit(fmt(d["hi"]))
        rm = QtWidgets.QPushButton("×")
        rm.setFixedWidth(24)
        rm.setToolTip("この条件を削除")
        g.addWidget(w.on, 0, 0)
        g.addWidget(w.key, 0, 1, 1, 3)
        g.addWidget(rm, 0, 4)
        for c, (e, t) in enumerate(((w.lo, "以上"), (w.hi, "以下"))):
            e.setPlaceholderText(t)
            e.editingFinished.connect(self.conds_changed)
            g.addWidget(e, 1, 1 + 2 * c)
        g.addWidget(QtWidgets.QLabel("～"), 1, 2)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        w.on.toggled.connect(self.conds_changed)
        w.key.currentIndexChanged.connect(self.conds_changed)
        w.key.currentIndexChanged.connect(lambda _: QtCore.QTimer.singleShot(0, lambda: w.key.lineEdit().setCursorPosition(0)))
        w.key.lineEdit().setCursorPosition(0)
        rm.clicked.connect(lambda: self.remove_cond_row(w))
        self.cond_rows.append(w)
        self.cond_lay.addWidget(w)
        if focus:
            w.key.setFocus()

    def remove_cond_row(self, w, update=True):
        self.cond_rows.remove(w)
        for x in (w.lo, w.hi, w.key):
            x.blockSignals(True)
        self.cond_lay.removeWidget(w)
        w.hide()
        w.deleteLater()
        if update:
            self.conds_changed()

    def conds_changed(self, *_):
        if self._busy:
            return
        new, self.cond_err = [], ""
        for w in self.cond_rows:
            v = []
            for e in (w.lo, w.hi):
                try:
                    v.append(parse(e.text()))
                    e.setStyleSheet("")
                except ValueError:
                    e.setStyleSheet("background:#F8CBAD")
                    self.cond_err = "数値で入力してください（この条件は使っていません）"
            if len(v) < 2:
                continue
            if None not in v and v[0] > v[1]:
                for e in (w.lo, w.hi):
                    e.setStyleSheet("background:#F8CBAD")
                self.cond_err = "下限が上限より大きくなっています（この条件は使っていません）"
                continue
            new.append({"key": w.key.currentData(), "lo": v[0], "hi": v[1], "on": w.on.isChecked()})
        if new != self.filters:
            self.filters = new
            self.db.set_setting("filters", new)
            self.redraw()
            self.filter_table()
        else:
            self.show_cond_message()

    def show_cond_message(self):
        text = "\n".join(x for x in (getattr(self, "cond_err", ""), getattr(self, "cond_info", "")) if x)
        self.cond_msg.setText(text)
        self.cond_msg.setStyleSheet("color:#C00000" if getattr(self, "cond_err", "") else "")
        self.cond_msg.setVisible(bool(text))

    def label_mode_changed(self, *_):
        self.db.set_setting("label_mode", self.lab_mode.currentData())
        self.plot.set_label_mode(self.lab_mode.currentData())

    def show_label_count(self, shown, total):
        self.label_info.setText("ラベル %d / %d硝材%s" % (shown, total, "（拡大すると増えます）" if shown < total and self.plot.label_mode == "auto" else "")
                                if total else "")

    # ---- 式の行
    def add_line_row(self, d=None, focus=False):
        d = d or {"expr": "", "on": True, "color": lines.COLORS[len(self.line_rows) % len(lines.COLORS)]}
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        w.on = QtWidgets.QCheckBox(checked=d["on"])
        w.on.setToolTip("この式を使う")
        w.expr = QtWidgets.QLineEdit(d["expr"])
        w.expr.setPlaceholderText("例: nd = -0.01*vd + 2.2")
        w.expr.setCursorPosition(0)
        w.color = QtWidgets.QPushButton()
        w.color.setFixedWidth(24)
        w.color.setToolTip("線の色")
        w.col = d["color"]
        w.color.setStyleSheet("background:%s" % w.col)
        rm = QtWidgets.QPushButton("×")
        rm.setFixedWidth(24)
        rm.setToolTip("この式を削除")
        for x in (w.on, w.expr, w.color, rm):
            h.addWidget(x)
        w.on.toggled.connect(self.lines_changed)
        w.expr.editingFinished.connect(self.lines_changed)
        w.color.clicked.connect(lambda: self.pick_line_color(w))
        rm.clicked.connect(lambda: self.remove_line_row(w))
        self.line_rows.append(w)
        self.line_lay.addWidget(w)
        if focus:
            w.expr.setFocus()

    def pick_line_color(self, w):
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor(w.col), self, "線の色")
        if c.isValid():
            w.col = c.name()
            w.color.setStyleSheet("background:%s" % w.col)
            self.lines_changed()

    def remove_line_row(self, w, update=True):
        self.line_rows.remove(w)
        w.expr.blockSignals(True)  # 消える行の入力確定で二重に反映しない
        self.line_lay.removeWidget(w)
        w.hide()
        w.deleteLater()
        if update:
            self.lines_changed()

    def lines_changed(self, *_):
        if self._busy:
            return
        new = [{"expr": w.expr.text().strip(), "on": w.on.isChecked(), "color": w.col} for w in self.line_rows if w.expr.text().strip()]
        p = self.preset
        if new == p.get("lines", []) and self.line_filter.isChecked() == p.get("line_filter", False):
            self.check_lines()
            return
        p["lines"], p["line_filter"] = new, self.line_filter.isChecked()
        self.save_presets()
        self.redraw()

    def check_lines(self):
        """入力中の式の誤りを、欄の色と文で知らせる"""
        errs = []
        for w in self.line_rows:
            err = ""
            if w.expr.text().strip():
                try:
                    lines.Formula(w.expr.text(), self.preset)
                except ValueError as e:
                    err = str(e)
                    errs.append("%s → %s" % (w.expr.text().strip(), err))
            w.expr.setStyleSheet("background:#F8CBAD" if err else "")
            w.expr.setToolTip(err or "特性名（nd、νd、θgFなど）か x、y で書く。= のほか < > <= >= も使える")
        self.line_msg.setText("\n".join(errs) or getattr(self, "line_info", ""))
        self.line_msg.setStyleSheet("color:#C00000" if errs else "")
        self.line_msg.setVisible(bool(self.line_msg.text()))

    def _key_combo(self, none=False):
        cb = QtWidgets.QComboBox()
        cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(14)
        cb.none = none
        make_searchable(cb)
        cb.currentIndexChanged.connect(self.key_changed)
        cb.currentIndexChanged.connect(lambda _: QtCore.QTimer.singleShot(0, lambda: cb.lineEdit().setCursorPosition(0)))
        return cb

    def _build_detail(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("硝材名で検索（Enter）")
        self.search.returnPressed.connect(self.do_search)
        self.search_model = QtCore.QStringListModel()
        c = QtWidgets.QCompleter(self.search_model, self)
        c.setFilterMode(Qt.MatchContains)
        c.setCaseSensitivity(Qt.CaseInsensitive)
        c.activated.connect(lambda _: QtCore.QTimer.singleShot(0, self.do_search))
        self.search.setCompleter(c)
        self.detail_head = QtWidgets.QLabel("点をクリックすると特性を表示します")
        self.detail_head.setWordWrap(True)
        self.detail = QtWidgets.QTableWidget(0, 2)
        self.detail.setHorizontalHeaderLabels(["特性", "値"])
        self.detail.verticalHeader().hide()
        self.detail.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.detail.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        h = QtWidgets.QHBoxLayout()
        self.btn_edit = QtWidgets.QPushButton("編集")
        self.btn_copy = QtWidgets.QPushButton("複製して登録")
        self.btn_edit.clicked.connect(lambda: self.edit_glass(self.current))
        self.btn_copy.clicked.connect(lambda: self.new_glass(self.current))
        h.addWidget(self.btn_edit)
        h.addWidget(self.btn_copy)
        self.btn_near = QtWidgets.QPushButton("近い硝材を探す")
        self.btn_near.setToolTip("nd・νd・θgF の近い硝材を全メーカーから探して比較する（Ctrl+F）")
        self.btn_near.clicked.connect(lambda: self.find_similar(self.current))
        for x in (self.search, self.detail_head):
            v.addWidget(x)
        v.addWidget(self.detail, 1)
        v.addWidget(self.btn_near)
        v.addLayout(h)
        d = QtWidgets.QDockWidget("硝材の詳細")
        d.setWidget(w)
        self.addDockWidget(Qt.RightDockWidgetArea, d)
        self.dock_det = d
        self.current = None
        self.show_detail(None)

    def _build_table(self):
        self.table_page = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(self.table_page)
        h = QtWidgets.QHBoxLayout()
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("硝材名・メーカー・備考で絞り込み")
        self.filter.textChanged.connect(self.filter_table)
        h.addWidget(self.filter, 1)
        self.only_user = QtWidgets.QCheckBox("ユーザー定義のみ")
        self.only_user.toggled.connect(self.filter_table)
        h.addWidget(self.only_user)
        self.use_cond = QtWidgets.QCheckBox("特性の条件で絞り込む", checked=True)
        self.use_cond.setToolTip("左パネルの「特性の範囲で絞り込み」の条件を一覧にも使う")
        self.use_cond.toggled.connect(self.filter_table)
        h.addWidget(self.use_cond)
        self.table_info = QtWidgets.QLabel()
        h.addWidget(self.table_info)
        v.addLayout(h)
        h = QtWidgets.QHBoxLayout()
        for t, fn in (("硝材を登録", lambda: self.new_glass()), ("編集", lambda: self.edit_glass(self.table_glass())),
                      ("削除", self.delete_glass), ("近い硝材を探す", lambda: self.find_similar(self.table_glass())),
                      ("選択行を比較", self.compare_selected)):
            b = QtWidgets.QPushButton(t)
            b.clicked.connect(fn)
            h.addWidget(b)
        h.addWidget(QtWidgets.QLabel("選択行の表示:"))
        for k, t in VIS:
            b = QtWidgets.QPushButton(t)
            b.clicked.connect(lambda _, k=k: self.set_visibility(k))
            h.addWidget(b)
        h.addStretch(1)
        v.addLayout(h)
        self.heads = ["メーカー", "硝材", "区分", "分類", "表示", "低Tg"] + [label(k) for k in TABLE_KEYS] + ["備考", "取り込み元", "更新"]
        t = self.table = QtWidgets.QTableWidget(0, len(self.heads))
        t.setHorizontalHeaderLabels(self.heads)
        t.setSortingEnabled(True)
        t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setDefaultSectionSize(22)
        t.doubleClicked.connect(lambda _: self.edit_glass(self.table_glass()))
        t.itemSelectionChanged.connect(lambda: self.table_glass() and self.show_detail(self.table_glass()))
        v.addWidget(t, 1)

    def _build_menu(self):
        m = self.menuBar()

        def act(menu, text, fn, key=None):
            a = menu.addAction(text)
            a.triggered.connect(lambda _=False: fn())
            if key:
                a.setShortcut(key)
        f = m.addMenu("ファイル")
        act(f, "カタログを取り込む...（公式Excel, AGF, CSV）", self.import_file, "Ctrl+O")
        act(f, "取り込み用CSVのひな形を保存...", self.save_template)
        f.addSeparator()
        act(f, "グラフを画像で保存...", self.save_image, "Ctrl+S")
        act(f, "表示中の硝材をCSVで保存...", self.export_csv)
        f.addSeparator()
        act(f, "終了", self.close)
        g = m.addMenu("硝材")
        act(g, "ユーザー定義の硝材を登録...", self.new_glass, "Ctrl+N")
        act(g, "近い硝材を探す...", lambda: self.find_similar(self.current), "Ctrl+F")
        act(g, "更新履歴...", lambda: HistoryDialog(self, self.db).exec_())
        c = m.addMenu("メーカーの配布ページ")
        for t, u in LINKS:
            act(c, t, lambda u=u: QtGui.QDesktopServices.openUrl(QtCore.QUrl(u)))
        s = m.addMenu("表示")
        s.addAction(self.dock_set.toggleViewAction())
        s.addAction(self.dock_det.toggleViewAction())

    # ================================================================ データ
    def reload_glasses(self):
        self.glasses = self.db.all()
        keys = ordered_keys({k for g in self.glasses for k in g.props} | set(MAIN_KEYS))
        busy, self._busy = self._busy, True
        self.all_keys = keys
        for cb in self.key_cb.values():
            cur = cb.currentData()
            cb.clear()
            if cb.none:
                cb.addItem("（なし）", None)
            for k in keys:
                cb.addItem(label(k), k)
            cb.setCurrentIndex(max(0, cb.findData(cur)))
        off = {g for g, c in self.group_cb.items() if not c.isChecked()} if self.group_cb else set(self.db.get_setting("groups_off", []))
        for c in self.group_cb.values():
            c.setParent(None)
            c.deleteLater()
        order = ["OHARA S", "OHARA L", "HOYA", "CDGM", "SCHOTT", "SUMITA", "HIKARI"]
        groups = sorted({g.group for g in self.glasses}, key=lambda x: (order.index(x) if x in order else 9, x))
        self.group_cb = {}
        for i, n in enumerate(groups):
            c = self.group_cb[n] = QtWidgets.QCheckBox("%s %s" % (SYMBOLS.get(n.split()[0], "□"), n), checked=n not in off)
            c.toggled.connect(self.groups_changed)
            self.group_lay.addWidget(c, i // 3, i % 3)
        for w in list(self.cond_rows):
            self.remove_cond_row(w, update=False)
        for d in self.filters:
            self.add_cond_row(d)
        self.search_model.setStringList(sorted({g.name for g in self.glasses}))
        self.fill_table()
        self._busy = busy

    def groups_changed(self, *_):
        self.db.set_setting("groups_off", [n for n, c in self.group_cb.items() if not c.isChecked()])
        self.redraw()

    def fill_table(self):
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(self.glasses))
        vis = dict(VIS)
        for r, g in enumerate(self.glasses):
            row = [g.maker, g.name, "ユーザー定義" if g.source == "user" else "公式", g.status, vis[g.visibility], "○" if g.low_tg else ""]
            row += [g.props.get(k) for k in TABLE_KEYS] + [g.note, g.origin, g.updated]
            for c, v in enumerate(row):
                it = QtWidgets.QTableWidgetItem()
                if v is not None:
                    it.setData(Qt.DisplayRole, v)
                if 6 <= c < 6 + len(TABLE_KEYS) and TABLE_KEYS[c - 6] in g.calc:
                    it.setForeground(QtGui.QColor("#0070C0"))
                    it.setToolTip("推定値")
                if g.source == "user":
                    it.setBackground(QtGui.QColor("#DDEBF7"))
                t.setItem(r, c, it)
            t.item(r, 0).setData(Qt.UserRole, g.id)
        t.setSortingEnabled(True)
        t.resizeColumnsToContents()
        for c in range(6, 6 + len(TABLE_KEYS)):
            t.setColumnWidth(c, min(t.columnWidth(c), 130))
        self.filter_table()

    def filter_table(self):
        q = self.filter.text().lower()
        by = {g.id: g for g in self.glasses}
        ok = {g.id for g in search.matching(self.glasses, self.filters if self.use_cond.isChecked() else [])[0]}
        n = 0
        for r in range(self.table.rowCount()):
            g = by[self.table.item(r, 0).data(Qt.UserRole)]
            hit = q in ("%s %s %s" % (g.maker, g.name, g.note)).lower() and (not self.only_user.isChecked() or g.source == "user")
            hit = hit and g.id in ok
            n += hit
            self.table.setRowHidden(r, not hit)
        self.table_info.setText("%d / %d硝材" % (n, len(self.glasses)))

    def table_glass(self):
        rows = self.selected_glasses()
        return rows[0] if rows else None

    def selected_glasses(self):
        ids = [self.table.item(i.row(), 0).data(Qt.UserRole) for i in self.table.selectionModel().selectedRows()
               if not self.table.isRowHidden(i.row())]
        by = {g.id: g for g in self.glasses}
        return [by[i] for i in ids if i in by]

    def changed(self, g=None):
        """データ更新後の再表示"""
        self.reload_glasses()
        self.redraw()
        gid = g.id if g is not None else self.current.id if self.current else None
        cur = next((x for x in self.glasses if x.id == gid), None)
        self.show_detail(cur)
        if cur is not None:
            self.plot.select(cur)
        if self.similar is not None:
            t = next((x for x in self.glasses if x.id == self.similar.target.id), None)
            self.similar.set_target(t) if t is not None else self.similar.close()

    def find_similar(self, g):
        if g is None:
            self.statusBar().showMessage("基準にする硝材を選択してください", 4000)
            return
        if self.similar is None:
            self.similar = SimilarDialog(self, g)
        else:
            self.similar.set_target(g)
        self.plot.select(g)
        self.similar.show()
        self.similar.raise_()

    def compare_selected(self):
        gs = self.selected_glasses()
        if not 2 <= len(gs) <= MAX_COMPARE:
            self.statusBar().showMessage("比較する硝材を2～%d件選択してください（Ctrlを押しながらクリック）" % MAX_COMPARE, 6000)
            return
        CompareDialog(self, gs).exec_()

    def new_glass(self, template=None):
        d = GlassDialog(self, self.all_keys, template=template)
        self._save_dialog(d)

    def edit_glass(self, g):
        if g is None:
            self.statusBar().showMessage("硝材を選択してください", 4000)
            return
        self._save_dialog(GlassDialog(self, self.all_keys, glass=g))

    def _save_dialog(self, d):
        while d.exec_():
            g = d.result_glass
            dup = next((x for x in self.glasses if x.key == g.key and x.id != g.id), None)
            if dup is not None:
                QtWidgets.QMessageBox.warning(self, "登録済み", "%s の %s は既に登録されています（%s）" % (
                    dup.maker, dup.name, "ユーザー定義" if dup.source == "user" else "公式"))
                continue
            old = next((x for x in self.db.all() if x.id == g.id), None) if g.id else None
            self.db.save(g, commit=False)
            detail = {k: [old.props.get(k) if old else None, g.props.get(k)] for k in set(g.props) | set(old.props if old else ())
                      if not old or old.props.get(k) != g.props.get(k)}
            self.db.log("手入力", g, "編集" if old else "登録", detail)
            self.db.con.commit()
            self.changed(g)
            self.statusBar().showMessage("%s を保存しました" % g.name, 5000)
            return
        self.reload_glasses()  # キャンセル時、編集途中の値を捨てる
        self.redraw()

    def delete_glass(self):
        gs = [g for g in self.selected_glasses()]
        if not gs:
            return
        if any(g.source != "user" for g in gs):
            QtWidgets.QMessageBox.information(self, "削除", "削除できるのはユーザー定義の硝材だけです。公式の硝材は「非表示」にしてください")
            return
        if QtWidgets.QMessageBox.question(self, "削除", "%s を削除しますか？" % "、".join(g.name for g in gs[:10])) == QtWidgets.QMessageBox.Yes:
            self.db.backup()
            for g in gs:
                self.db.delete(g)
            self.changed()

    def set_visibility(self, v):
        gs = self.selected_glasses()
        for g in gs:
            g.visibility = v
            self.db.save(g, commit=False)
        self.db.con.commit()
        if gs:
            self.changed(gs[0])
            self.statusBar().showMessage("%d硝材の表示を変更しました" % len(gs), 4000)

    # ================================================================ グラフ設定
    @property
    def preset(self):
        return self.presets[self.preset_box.currentText()]

    def load_preset(self):
        if self._busy or not self.preset_box.currentText():
            return
        self._busy = True
        p = self.preset
        for k in ("x", "y", "color", "color2"):
            self.key_cb[k].setCurrentIndex(max(0, self.key_cb[k].findData(p[k])))
        for a in "xy":
            self.inv[a].setChecked(p[a + "_inv"])
            for i, v in enumerate(p[a + "_range"] + p[a + "_step"]):
                self.rng[a, i].setText(fmt(v))
        for pair, vals in zip(self.bins, p["bins"]):
            for e, v in zip(pair, vals):
                e.setText(fmt(v))
        for w, k in ((self.xrev, "x_rev"), (self.yright, "y_right"), (self.lab, "labels"), (self.compat, "compat"),
                     (self.override, "override"), (self.normal_box, "normal_line")):
            w.setChecked(p[k])
        self.angle.setValue(p["label_angle"])
        self.fsize.setValue(p["font_size"])
        for line, vals in zip(self.normal, p["normal_ref"]):
            for e, v in zip(line, vals):
                e.setText(v if isinstance(v, str) else fmt(v))
        for w in list(self.line_rows):
            self.remove_line_row(w, update=False)
        for d in p.get("lines", []):
            self.add_line_row(d)
        self.line_filter.setChecked(p.get("line_filter", False))
        self._busy = False
        self.redraw()

    def key_changed(self):
        """軸の特性を変えたら、以前の範囲は意味を失うので自動に戻す"""
        if self._busy:
            return
        p = self.preset
        self._busy = True
        for a in "xy":
            if self.key_cb[a].currentData() != p[a]:
                for i in range(4):
                    self.rng[a, i].setText("")
        self._busy = False
        self.apply_settings()

    def apply_settings(self, *_):
        if self._busy:
            return
        p = self.preset
        new = {}
        try:
            for k in ("x", "y", "color", "color2"):
                new[k] = self.key_cb[k].currentData()
            for a in "xy":
                new[a + "_inv"] = self.inv[a].isChecked()
                v = [parse(self.rng[a, i].text()) for i in range(4)]
                if new[a + "_inv"] != p[a + "_inv"] and v[:2] == p[a + "_range"]:
                    v = [None] * 4  # 逆数の切り替えでも範囲を自動に戻す
                    for i in range(4):
                        self.rng[a, i].setText("")
                if None not in v[:2] and v[0] >= v[1]:
                    raise ValueError("%s軸の下限が上限以上です" % ("横" if a == "x" else "縦"))
                if any(s is not None and s <= 0 for s in v[2:]):
                    raise ValueError("目盛間隔は正の数にしてください")
                new[a + "_range"], new[a + "_step"] = v[:2], v[2:]
            new["bins"] = [[parse(e.text()) for e in pair] for pair in self.bins]
            ref = [[l[0].text(), parse(l[1].text()), parse(l[2].text())] for l in self.normal]
            if self.normal_box.isChecked() and (None in ref[0] + ref[1] or ref[0][1] == ref[1][1]):
                raise ValueError("正常分散直線には、νdの異なる2硝種の値が必要です")
            new["normal_ref"] = ref
        except ValueError as e:
            self.statusBar().showMessage("設定を反映できません: %s" % e, 8000)
            return
        for w, k in ((self.xrev, "x_rev"), (self.yright, "y_right"), (self.lab, "labels"), (self.compat, "compat"),
                     (self.override, "override"), (self.normal_box, "normal_line")):
            new[k] = w.isChecked()
        new["label_angle"], new["font_size"] = self.angle.value(), self.fsize.value()
        if all(p.get(k) == v for k, v in new.items()):
            return
        if (new["x"], new["y"], new["x_inv"], new["y_inv"], new["x_rev"]) != (p["x"], p["y"], p["x_inv"], p["y_inv"], p["x_rev"]):
            p["offsets"] = {}  # 点の配置が変わるので、ラベル位置は引き継がない
        p.update(new)
        self.save_presets()
        self.redraw()

    def redraw(self, *_):
        if self._busy:
            return
        p = self.preset
        hidden = hidden_by_rule(self.glasses, p["compat"])
        off = {n for n, c in self.group_cb.items() if not c.isChecked()}
        self.shown = presets.visible(self.glasses, p, hidden, off, self.user_cb.isChecked(), self.low_box.currentData())
        cond = [q for q in lines.parse_all(p) if q[0].is_condition]
        self.line_info = ""
        if cond:
            hit = lines.matching(self.shown, p, cond)
            self.line_info = "不等式を全て満たす硝材: %d / %d" % (len(hit), len(self.shown))
            if p.get("line_filter"):
                self.shown = hit
        self.check_lines()
        self.cond_info = ""
        if search.active(self.filters):
            n = len(self.shown)
            self.shown, unknown = search.matching(self.shown, self.filters)
            self.cond_info = "条件に合う硝材: %d / %d" % (len(self.shown), n)
            if unknown:
                self.cond_info += "（ほかに値が無く判定できない硝材 %d: %s）" % (
                    len(unknown), ", ".join(g.name for g in unknown[:5]) + (" ほか" if len(unknown) > 5 else ""))
        self.show_cond_message()
        self.missing = self.plot.draw_map(self.shown, p)
        if p["normal_line"]:
            self.normal_eq.setText("θgF = %.7f × νd + %.6f" % presets.normal_line(p))
        nocol = sum(1 for q in self.plot.points if q[3] is None)
        msg = "表示 %d硝材" % len(self.plot.points) + ("（特性の条件で絞り込み中）" if self.cond_info else "")
        if self.missing:
            msg += "　／　軸の値が無く表示できない硝材 %d: %s" % (
                len(self.missing), ", ".join(g.name for g in self.missing[:8]) + (" ほか" if len(self.missing) > 8 else ""))
        if nocol:
            msg += "　／　色分けの値なし %d" % nocol
        self.statusBar().showMessage(msg)
        self.db.set_setting("last_preset", self.preset_box.currentText())

    def save_presets(self):
        self.db.set_setting("presets", [[n, p] for n, p in self.presets.items()])

    def arrange(self):
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.plot.arrange_labels()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def preset_save_as(self):
        n, ok = QtWidgets.QInputDialog.getText(self, "別名で保存", "グラフの名前", text=self.preset_box.currentText() + " のコピー")
        n = n.strip()
        if not ok or not n:
            return
        if n in self.presets:
            QtWidgets.QMessageBox.warning(self, "別名で保存", "同じ名前のグラフがあります")
            return
        self.presets[n] = copy.deepcopy(self.preset)
        self.save_presets()
        self.preset_box.addItem(n)
        self.preset_box.setCurrentText(n)

    def preset_reset(self):
        n = self.preset_box.currentText()
        if n not in self.excel:
            QtWidgets.QMessageBox.information(self, "初期値に戻す", "追加したグラフには初期値がありません")
            return
        if QtWidgets.QMessageBox.question(self, "初期値に戻す", "「%s」の設定とラベル位置をExcel版の初期値に戻しますか？" % n) == QtWidgets.QMessageBox.Yes:
            keep = {k: self.preset[k] for k in ("lines", "line_filter") if self.preset.get(k)}  # 入力した式は消さない
            self.presets[n] = dict(copy.deepcopy(self.excel[n]), **keep)
            self.save_presets()
            self.load_preset()

    def preset_delete(self):
        n = self.preset_box.currentText()
        if n in self.excel:
            QtWidgets.QMessageBox.information(self, "削除", "Excel版にあるグラフは削除できません")
            return
        if QtWidgets.QMessageBox.question(self, "削除", "グラフ「%s」を削除しますか？" % n) == QtWidgets.QMessageBox.Yes:
            del self.presets[n]
            self.save_presets()
            self.preset_box.removeItem(self.preset_box.currentIndex())

    # ================================================================ 詳細・検索
    def show_detail(self, g):
        self.current = g
        self.btn_edit.setEnabled(g is not None)
        self.btn_copy.setEnabled(g is not None)
        self.btn_near.setEnabled(g is not None)
        if g is None:
            self.detail.setRowCount(0)
            self.detail_head.setText("点をクリックすると特性を表示します")
            return
        head = "<b style='font-size:14pt'>%s</b><br>%s%s%s" % (
            QtCore.QCoreApplication.translate("", g.name).replace("<", "&lt;"), g.maker.replace("<", "&lt;"),
            "　低Tg材" if g.low_tg else "", "　<span style='color:#0070C0'>ユーザー定義</span>" if g.source == "user" else "")
        if g.status:
            head += "　分類: %s" % g.status
        if g.xref:
            head += "<br>同等品: " + "、".join("%s %s" % kv for kv in g.xref.items()).replace("<", "&lt;")
        if g.note:
            head += "<br>備考: " + g.note.replace("<", "&lt;")
        self.detail_head.setText(head)
        self.detail_head.setMinimumHeight(self.detail_head.heightForWidth(max(self.detail_head.width(), 200)))
        keys = ordered_keys(g.props)
        self.detail.setRowCount(len(keys))
        for r, k in enumerate(keys):
            self.detail.setItem(r, 0, QtWidgets.QTableWidgetItem(label(k)))
            self.detail.setItem(r, 1, QtWidgets.QTableWidgetItem(fmt(g.props[k]) + (" (推定)" if k in g.calc else "")))

    def do_search(self):
        q = name_key(self.search.text())
        if not q:
            return
        g = next((x for x in self.glasses if name_key(x.name) == q), None) or next(
            (x for x in self.glasses if q in name_key(x.name)), None)
        if g is None:
            self.statusBar().showMessage("「%s」は見つかりません" % self.search.text(), 5000)
            return
        self.show_glass(g)

    def show_glass(self, g):
        """詳細に出し、グラフ上で選択する"""
        self.tabs.setCurrentIndex(0)
        self.show_detail(g)
        if not self.plot.select(g, center=True):
            why = "軸の値が無い" if g in self.missing else "表示対象外"
            self.statusBar().showMessage("%s は現在のグラフには出ていません（%s）" % (g.name, why), 8000)

    # ================================================================ 入出力
    def import_file(self, path=None):
        if not path:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "カタログを取り込む", self.db.get_setting("import_dir", ROOT),
                "カタログ (*.xlsx *.xlsm *.agf *.zip *.csv *.txt *.tsv);;すべて (*)")
        if not path:
            return
        self.db.set_setting("import_dir", os.path.dirname(path))
        d = ImportDialog(self, self.db, path)
        if d.exec_():
            self.changed()
            self.statusBar().showMessage("%d件を反映しました" % d.count, 6000)

    def save_template(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "ひな形を保存", os.path.join(ROOT, "硝材登録ひな形.csv"), "CSV (*.csv)")
        if path:
            self._write_csv(path, [["メーカー", "硝材名", "低Tg材"] + [label(k) for k in TABLE_KEYS] + ["備考"],
                                   ["HOYA", "（例）NEW-1", "No", 1.8, 40, 0.57] + [""] * (len(TABLE_KEYS) - 3) + ["この行は消してください"]])

    def export_csv(self):
        path = self.ask_csv("硝材一覧.csv")
        if path:
            p = self.preset
            keys = list(dict.fromkeys(TABLE_KEYS + [k for k in [p["x"], p["y"], p["color"], p["color2"]] + [c["key"] for c in search.active(self.filters)] if k]))
            self._write_csv(path, [["メーカー", "硝材名", "低Tg材"] + [label(k) for k in keys] + ["備考"]] + [
                [g.maker, g.name, "Yes" if g.low_tg else "No"] + [fmt(g.props.get(k)) for k in keys] + [g.note] for g in self.shown])

    def ask_csv(self, name):
        return QtWidgets.QFileDialog.getSaveFileName(self, "CSVで保存", os.path.join(ROOT, name), "CSV (*.csv)")[0]

    def _write_csv(self, path, rows):
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerows(rows)
            self.statusBar().showMessage("保存しました: %s" % path, 6000)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "保存できません", str(e))

    def save_image(self):
        name = self.preset_box.currentText()
        for ch in '\\/:*?"<>|':
            name = name.replace(ch, "_")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "グラフを保存", os.path.join(ROOT, name + ".png"),
                                                        "PNG (*.png);;SVG (*.svg);;PDF (*.pdf)")
        if path:
            try:
                self.plot.fig.savefig(path, dpi=200)
                self.statusBar().showMessage("保存しました: %s" % path, 6000)
            except (OSError, ValueError) as e:
                QtWidgets.QMessageBox.warning(self, "保存できません", str(e))

    def closeEvent(self, e):
        if self.similar is not None:
            self.similar.close()
        self.db.close()
        super(MainWindow, self).closeEvent(e)


def setup():
    matplotlib.rcParams["font.family"] = ["Meiryo", "Yu Gothic", "MS Gothic", "sans-serif"]
    matplotlib.rcParams["axes.unicode_minus"] = False
    matplotlib.rcParams["svg.fonttype"] = "none"
    QtWidgets.QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setFont(QtGui.QFont("Meiryo UI", 9))
    return app


def main():
    app = setup()

    def hook(t, v, tb):  # 画面の処理中の例外で終了させず、内容を見せる
        text = "".join(traceback.format_exception(t, v, tb))
        sys.stderr.write(text) if sys.stderr else None
        QtWidgets.QMessageBox.critical(None, "エラー", text[-1500:])
    sys.excepthook = hook
    if not os.path.exists(DB_PATH):
        QtWidgets.QMessageBox.critical(None, "データベースがありません", "%s が見つかりません。\nREADMEの「データベースを作り直す」を参照してください" % DB_PATH)
        return 1
    w = MainWindow()
    w.show()
    return app.exec_()
