"""硝材登録・取り込み・履歴のダイアログ"""
import json
import os

from PyQt5 import QtCore, QtGui, QtWidgets

from . import dispersion, importers
from .db import Glass, is_low_tg, new_status, ohara_series
from .fields import MAIN_FIELDS, label, ordered_keys

Qt = QtCore.Qt
FORM_KEYS = ["nd", "vd", "P_g_F", "density", "lambda80", "lambda70", "cte_-30_70", "dndT_rel_HeNe_40_60",
             "HK", "FA", "Tg", "At", "E"]


def fmt(v):
    return "" if v is None else repr(int(v)) if v == int(v) and abs(v) < 1e15 else "%.10g" % v


def parse(text):
    """入力欄 → 数値。空欄はNone、数値でなければValueError"""
    t = text.strip()
    if not t:
        return None
    v = float(t)
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError(t)
    return v


class GlassDialog(QtWidgets.QDialog):
    """硝材の登録・編集。glassを渡すと編集、templateを渡すと値を複製して新規登録"""

    def __init__(self, parent, all_keys, glass=None, template=None):
        super(GlassDialog, self).__init__(parent)
        self.glass = glass
        src = glass or template
        self.setWindowTitle("硝材の編集" if glass else "ユーザー定義硝材の登録")
        self.resize(940, 640)
        self.name = QtWidgets.QLineEdit(glass.name if glass else "")
        self.maker = QtWidgets.QComboBox(editable=True)
        self.maker.addItems(importers.MAKERS)
        self.maker.setCurrentText(src.maker if src else "HOYA")
        self.low = QtWidgets.QCheckBox("低Tg材（モールド用）")
        self.low.setChecked(bool(src and src.low_tg))
        self._low_touched = bool(src)
        self.low.clicked.connect(lambda: setattr(self, "_low_touched", True))
        self.name.textChanged.connect(self._auto_low)
        self.maker.currentTextChanged.connect(self._auto_low)
        self.note = QtWidgets.QLineEdit(glass.note if glass else "")
        self.note.setPlaceholderText("入手元・入手日・暫定値かどうか など")

        form = QtWidgets.QFormLayout()
        form.addRow("硝材名 *", self.name)
        form.addRow("メーカー *", self.maker)
        form.addRow("", self.low)
        self.edits = {}
        for k in FORM_KEYS:
            e = QtWidgets.QLineEdit(fmt(src.props.get(k)) if src else "")
            if src and k in src.calc:
                e.setToolTip("推定値")
            e.setMinimumWidth(130)
            self.edits[k] = e
            form.addRow(label(k) + (" *" if k in ("nd", "vd") else ""), e)
        form.addRow("備考", self.note)
        left = QtWidgets.QWidget()
        left.setLayout(form)

        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["特性", "値"])
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for k in ordered_keys(src.props if src else []):
            if k not in FORM_KEYS:
                self._add_row(k, fmt(src.props[k]))
        self.key = QtWidgets.QComboBox()
        for k in ordered_keys(set(all_keys) | {k for k, _ in MAIN_FIELDS}):
            if k not in FORM_KEYS:
                self.key.addItem(label(k), k)
        make_searchable(self.key)
        add = QtWidgets.QPushButton("追加")
        add.clicked.connect(self._add_clicked)
        rm = QtWidgets.QPushButton("選択行を削除")
        rm.clicked.connect(lambda: [self.table.removeRow(r) for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)])
        hb = QtWidgets.QHBoxLayout()
        hb.addWidget(self.key, 1)
        hb.addWidget(add)
        hb.addWidget(rm)
        box = QtWidgets.QGroupBox("その他の特性")
        vb = QtWidgets.QVBoxLayout(box)
        vb.addWidget(self.table)
        vb.addLayout(hb)

        self.formula = QtWidgets.QComboBox()
        for n, t in dispersion.AGF_FORMULAS.items():
            self.formula.addItem("%d: %s" % (n, t), n)
        self.formula.setCurrentIndex(1)
        self.coef = QtWidgets.QLineEdit()
        self.coef.setPlaceholderText("係数を空白かカンマ区切りで（Zemaxの並び順。Sellmeier 1なら B1 C1 B2 C2 B3 C3）")
        calc = QtWidgets.QPushButton("nd・νd・θgFなどを計算")
        calc.clicked.connect(self._calc)
        dbox = QtWidgets.QGroupBox("分散式から計算（任意）")
        dl = QtWidgets.QVBoxLayout(dbox)
        dl.addWidget(self.formula)
        dl.addWidget(self.coef)
        dl.addWidget(calc)
        right = QtWidgets.QVBoxLayout()
        right.addWidget(box, 1)
        right.addWidget(dbox)

        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Save).setText("保存")
        bb.button(QtWidgets.QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(left, 1)
        top.addLayout(right, 1)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(top, 1)
        lay.addWidget(bb)

    def _auto_low(self):
        if not self._low_touched:
            self.low.setChecked(is_low_tg(self.maker.currentText().strip(), self.name.text()))

    def _add_row(self, key, value=""):
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.UserRole) == key:
                if value:
                    self.table.item(r, 1).setText(value)
                return r
        r = self.table.rowCount()
        self.table.insertRow(r)
        it = QtWidgets.QTableWidgetItem(label(key))
        it.setData(Qt.UserRole, key)
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, 0, it)
        self.table.setItem(r, 1, QtWidgets.QTableWidgetItem(value))
        return r

    def _add_clicked(self):
        k = self.key.itemData(self.key.findText(self.key.currentText()))
        if k:
            r = self._add_row(k)
            self.table.setCurrentCell(r, 1)
            self.table.editItem(self.table.item(r, 1))

    def _calc(self):
        try:
            c = [float(x) for x in self.coef.text().replace(",", " ").split()]
            if len(c) < 3:
                raise ValueError("係数が足りません")
            out = dispersion.constants(self.formula.currentData(), c)
            if not 1.2 < out["nd"] < 3:
                raise ValueError("nd=%g となり硝材として不自然です。式と係数の並びを確認してください" % out["nd"])
        except (ValueError, ZeroDivisionError, OverflowError, TypeError) as e:
            QtWidgets.QMessageBox.warning(self, "計算できません", str(e))
            return
        for k, v in out.items():
            if k in self.edits:
                self.edits[k].setText(fmt(v))
            else:
                self._add_row(k, fmt(v))

    def accept(self):
        name, maker = self.name.text().strip(), self.maker.currentText().strip()
        if not name or not maker:
            QtWidgets.QMessageBox.warning(self, "入力不足", "硝材名とメーカーを入力してください")
            return
        props = {}
        rows = [(k, e.text()) for k, e in self.edits.items()]
        rows += [(self.table.item(r, 0).data(Qt.UserRole), self.table.item(r, 1).text()) for r in range(self.table.rowCount())]
        for k, t in rows:
            try:
                v = parse(t)
            except ValueError:
                QtWidgets.QMessageBox.warning(self, "数値ではありません", "%s: %s" % (label(k), t))
                return
            if v is not None:
                props[k] = v
        if "nd" not in props or "vd" not in props:
            QtWidgets.QMessageBox.warning(self, "入力不足", "nd と νd は必須です")
            return
        if not 1.2 < props["nd"] < 3 or not 5 < props["vd"] < 150:
            QtWidgets.QMessageBox.warning(self, "値の確認", "nd は1.2～3、νd は5～150の範囲で入力してください")
            return
        g = self.glass or Glass(maker, name, source="user")
        g.calc = {k for k in g.calc if props.get(k) == g.props.get(k)}
        g.name, g.maker, g.props, g.low_tg, g.note = name, maker, props, self.low.isChecked(), self.note.text().strip()
        g.series = ohara_series(name) if maker == "OHARA" else ""
        self.result_glass = g
        super(GlassDialog, self).accept()


def make_searchable(cb):
    """選択肢の多いコンボボックスを、部分一致で検索できるようにする"""
    cb.setEditable(True)
    cb.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
    c = QtWidgets.QCompleter(cb.model(), cb)
    c.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
    c.setFilterMode(Qt.MatchContains)
    c.setCaseSensitivity(Qt.CaseInsensitive)
    cb.setCompleter(c)

    def fix():  # 一覧に無い文字列のまま確定されたら、直前の選択に戻す
        if cb.findText(cb.currentText()) < 0:
            cb.setEditText(cb.itemText(cb.currentIndex()))
    cb.lineEdit().editingFinished.connect(fix)


KIND_COLOR = {"新規": "#E2F0D9", "変更": "#FFF2CC", "公式化": "#DDEBF7", "消失": "#F8CBAD"}
KIND_HELP = {"新規": "データベースに追加", "変更": "値を更新", "公式化": "ユーザー定義を公式データに置き換え",
             "消失": "ファイルに無い → チェックすると廃止扱い（非表示）"}


class ImportDialog(QtWidgets.QDialog):
    """取り込み内容の確認。チェックした行だけ反映する"""

    def __init__(self, parent, db, path):
        super(ImportDialog, self).__init__(parent)
        self.db, self.path = db, path
        self.setWindowTitle("カタログ取り込み - " + os.path.basename(path))
        self.resize(980, 640)
        self.maker = QtWidgets.QComboBox()
        self.maker.addItem("自動判別", None)
        for m in importers.MAKERS:
            self.maker.addItem(m, m)
        self.source = QtWidgets.QComboBox()
        self.source.addItem("公式カタログ", "catalog")
        self.source.addItem("ユーザー定義（公式リリース前の情報など）", "user")
        self.maker.currentIndexChanged.connect(self.reload)
        self.source.currentIndexChanged.connect(self.reload)
        self.info = QtWidgets.QLabel()
        self.info.setWordWrap(True)
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["反映", "メーカー", "硝材", "内容"])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        top = QtWidgets.QHBoxLayout()
        for w in (QtWidgets.QLabel("メーカー"), self.maker, QtWidgets.QLabel("データの種類"), self.source):
            top.addWidget(w)
        top.addStretch(1)
        for text, st in (("すべてチェック", Qt.Checked), ("すべて外す", Qt.Unchecked)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(lambda _, s=st: [self.table.item(r, 0).setCheckState(s) for r in range(self.table.rowCount())])
            top.addWidget(b)
        bb = QtWidgets.QDialogButtonBox()
        self.ok = bb.addButton("チェックした内容を反映", QtWidgets.QDialogButtonBox.AcceptRole)
        bb.addButton("キャンセル", QtWidgets.QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.info)
        lay.addWidget(self.table, 1)
        lay.addWidget(QtWidgets.QLabel("反映前にデータベースを data/backup へ自動保存します。（推）は分散式などからの推定値です。"))
        lay.addWidget(bb)
        self.reload()

    def reload(self):
        self.rows = []
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = importers.load(self.path, self.maker.currentData(), self.source.currentData())
            plan = self.db.plan(res.glasses)
            if self.source.currentData() == "user":
                plan = [r for r in plan if r[0] != "消失"]
            msg = list(res.messages)
        except Exception as e:  # 壊れたファイルなど。内容は画面に出す
            plan, msg = [], ["読み込めませんでした: %s" % e]
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        order = ["新規", "公式化", "変更", "消失"]
        self.rows = sorted((r for r in plan if r[0] in order), key=lambda r: order.index(r[0]))
        cnt = {k: sum(r[0] == k for r in plan) for k in order + ["同一"]}
        msg.append("　".join("%s %d件" % kv for kv in cnt.items()))
        self.info.setText("\n".join(msg))
        self.table.setRowCount(len(self.rows))
        for i, (kind, new, old, d) in enumerate(self.rows):
            g = new or old
            it = QtWidgets.QTableWidgetItem(kind)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            # 既存の公式データをユーザー定義の表で上書きする行は、意図を確認できるよう外しておく
            # 廃止品の新規追加も、必要なものだけ選べるよう外しておく
            risky = kind == "消失" or (kind == "新規" and new.status == "廃止") or (old is not None and old.source == "catalog" and new.source == "user")
            it.setCheckState(Qt.Unchecked if risky else Qt.Checked)
            it.setToolTip(KIND_HELP[kind])
            text = self._detail(kind, new, old, d)
            for c, x in enumerate((it, QtWidgets.QTableWidgetItem(g.maker), QtWidgets.QTableWidgetItem(g.name),
                                   QtWidgets.QTableWidgetItem(text))):
                x.setBackground(QtGui.QColor(KIND_COLOR[kind]))
                self.table.setItem(i, c, x)
            self.table.item(i, 3).setToolTip(text.replace("、", "\n")[:3000])
        self.table.resizeColumnsToContents()
        self.ok.setEnabled(bool(self.rows))

    @staticmethod
    def _detail(kind, new, old, d):
        if kind == "消失":
            return KIND_HELP[kind]
        if kind == "新規":
            keys = ordered_keys(d)[:8]
            return ("【廃止品】" if new.status == "廃止" else "") + "、".join("%s=%s%s" % (label(k), fmt(d[k][1]), "（推）" if k in new.calc else "") for k in keys) + (
                "、ほか%d特性" % (len(d) - len(keys)) if len(d) > len(keys) else "")
        chg = [k for k in ordered_keys(d) if d[k][0] is not None]
        add = [k for k in d if d[k][0] is None]
        out = ["%s: %s → %s%s" % (label(k), fmt(d[k][0]), fmt(d[k][1]) or "（削除）", "（推）" if k in new.calc else "") for k in chg]
        if add:
            out.append("%d特性を追加" % len(add))
        st = new_status(old, new)
        if st != old.status:
            out.append("分類: %s → %s" % (old.status or "なし", st or "なし"))
        if any(old.xref.get(m) != v for m, v in new.xref.items()):
            out.append("同等品情報を更新")
        return "、".join(out) or "値の変更なし"

    def accept(self):
        sel = [r for i, r in enumerate(self.rows) if self.table.item(i, 0).checkState() == Qt.Checked]
        if not sel:
            QtWidgets.QMessageBox.information(self, "取り込み", "反映する行がチェックされていません")
            return
        try:
            self.db.apply(sel, os.path.basename(self.path))
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "反映できませんでした", "データベースは変更していません。\n%s" % e)
            return
        self.count = len(sel)
        super(ImportDialog, self).accept()


class HistoryDialog(QtWidgets.QDialog):
    def __init__(self, parent, db):
        super(HistoryDialog, self).__init__(parent)
        self.setWindowTitle("更新履歴")
        self.resize(900, 520)
        rows = db.history()
        t = QtWidgets.QTableWidget(len(rows), 6)
        t.setHorizontalHeaderLabels(["日時", "取り込み元", "メーカー", "硝材", "操作", "内容（旧 → 新）"])
        t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        for i, r in enumerate(rows):
            d = json.loads(r[5])
            text = "、".join("%s: %s → %s" % (label(k), fmt(v[0]), fmt(v[1])) for k, v in list(d.items())[:30]
                            if isinstance(v, list) and len(v) == 2 and not isinstance(v[1], str))
            for c, v in enumerate(list(r[:5]) + [text]):
                t.setItem(i, c, QtWidgets.QTableWidgetItem(v or ""))
        t.resizeColumnsToContents()
        t.horizontalHeader().setStretchLastSection(True)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(t)
