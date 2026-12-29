"""硝材データベース (SQLite)"""
import datetime
import json
import os
import re
import shutil
import sqlite3

from .fields import name_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS glasses(
  id INTEGER PRIMARY KEY, maker TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL,
  series TEXT DEFAULT '', source TEXT NOT NULL DEFAULT 'catalog', low_tg INTEGER DEFAULT 0,
  status TEXT DEFAULT '', visibility TEXT DEFAULT 'auto', note TEXT DEFAULT '',
  xref TEXT DEFAULT '{}', props TEXT DEFAULT '{}', calc TEXT DEFAULT '[]', origin TEXT DEFAULT '', updated TEXT,
  UNIQUE(maker, name_key));
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, at TEXT, origin TEXT, maker TEXT, name TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


class Glass(object):
    """1硝材。propsは {特性キー: 数値}、calcはそのうち計算による推定値のキー"""
    __slots__ = ("id", "maker", "name", "series", "source", "low_tg", "status", "visibility", "note",
                 "xref", "props", "calc", "origin", "updated")

    def __init__(self, maker, name, props=None, series="", source="catalog", low_tg=None, status="",
                 visibility="auto", note="", xref=None, calc=(), origin="", updated="", id=None):
        self.id, self.maker, self.name = id, maker, str(name).strip()
        self.props, self.series, self.source = dict(props or {}), series, source
        self.low_tg = is_low_tg(maker, self.name) if low_tg is None else bool(low_tg)
        self.status, self.visibility, self.note = status, visibility, note
        self.xref, self.calc, self.origin, self.updated = dict(xref or {}), set(calc), origin, updated

    @property
    def key(self):
        return self.maker, name_key(self.name)

    @property
    def group(self):
        """表示の絞り込み単位。OHARAは系列(S/L)まで分ける"""
        return "OHARA %s" % self.series if self.maker == "OHARA" and self.series in ("S", "L") else self.maker


def is_low_tg(maker, name):
    """低Tg（モールド用）材の判定。HOYAはM-/MP-/MC-、OHARAはL-、CDGMはD-、SCHOTTはP-、HIKARIはQ-。
    SUMITAは硝種名で判定（公式Excelの Precision Molding の記載と一致する）"""
    n = name_key(name)
    if maker == "HOYA":
        return n.startswith(("M-", "MP-", "MC-"))
    if maker == "SUMITA":
        return bool(re.match(r"K-(CAFK|PFK|GFK|PBK|PMK|PSK\d|CSK|SKLD|LAFK|VC|CD|LCV|ZNSF|PSFN|PG)", n))
    prefix = {"OHARA": "L-", "CDGM": "D-", "SCHOTT": "P-", "HIKARI": "Q-"}.get(maker)
    return bool(prefix) and n.startswith(prefix)


def ohara_series(name):
    n = name_key(name)
    return "L" if n.startswith("L-") else "S" if n.startswith("S-") else ""


def _dec(v):
    s = repr(float(v))
    return len(s.split(".")[1]) if "." in s and "e" not in s else 12


def same_value(a, b):
    """旧値aと新値bが実質同じか。丸め差（1.496999 → 1.497）は同じ、精度の向上（1.516 → 1.51633）は変更とみなす"""
    if a is None or b is None:
        return a == b
    if a == b:
        return True
    d = min(_dec(a), _dec(b))
    return d < 12 and abs(a - b) <= 0.5000001 * 10 ** (-d) and (_dec(b) <= _dec(a) or abs(a - b) <= 1e-5 * abs(a))


def diff_props(old, new):
    """既存硝材に対する更新内容 {キー: (旧, 新)}。推定値は既存の値を上書きしない

    公式化のときだけは、公式の分散式から求めた屈折率・θgFで暫定値を置き換える
    （暫定ndと公式ndが混在した状態を残さないため）。
    """
    if (new.maker in ("CDGM", "SCHOTT", "SUMITA") and new.source == old.source == "catalog" and new.origin.lower().endswith((".agf", ".zip"))
            and any(k in old.props for k in ("HK", "E", "Tg", "rel_price"))):
        return {}  # 公式Excelの値がある硝材には、桁や推定値の違うAGFを重ねない（廃止の分類だけ使う）
    out = {}
    promoted = old.source == "user" and new.source != "user"
    for k, v in new.props.items():
        cur = old.props.get(k)
        if k in new.calc and cur is not None and k not in old.calc and not (
                promoted and k.startswith(("n_", "ne", "ve", "P_"))):
            continue
        if (cur != v) if promoted else not same_value(cur, v):
            out[k] = (cur, v)
    # 着色度はλ80かλ70の片方だけが載る。公式値が他方に変わったら、古い方を消す（色分けは大きい方で決まるため）
    for a, b in (("lambda80", "lambda70"), ("lambda70", "lambda80")):
        if new.source == "catalog" and a in new.props and a not in new.calc and b not in new.props and b in old.props:
            out[b] = (old.props[b], None)
    return out


def inactive(g):
    """参考品(Ref. / Ref.※)・廃止材"""
    return "Ref." in g.status or g.status == "廃止"


def new_status(old, new):
    """取り込み後の分類。廃止扱いの硝材が公式カタログに現役で載っていれば廃止を解く"""
    if new.status is None:  # 分類の情報が無いファイル
        return old.status
    if old.status == "Inquiry" and new.status != "Inquiry" and new.origin.lower().endswith((".agf", ".zip")):
        return old.status  # SCHOTTのAGFは受注品も廃止としているので、Excelの分類を優先する
    if new.status or (old.status == "廃止" and new.source == "catalog"):
        return new.status
    return old.status


class Database(object):
    def __init__(self, path):
        self.path = path
        folder = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(folder):
            os.makedirs(folder)
        self.con = sqlite3.connect(path)
        self.con.executescript(SCHEMA)
        self.con.commit()

    def close(self):
        self.con.close()

    # ---- 硝材
    _COLS = "id,maker,name,series,source,low_tg,status,visibility,note,xref,props,calc,origin,updated"

    def all(self):
        out = []
        for r in self.con.execute("SELECT %s FROM glasses ORDER BY id" % self._COLS):
            d = dict(zip(self._COLS.split(","), r))
            for k in ("xref", "props", "calc"):
                d[k] = json.loads(d[k])
            out.append(Glass(**d))
        return out

    def save(self, g, commit=True):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        g.updated = now
        vals = (g.maker, g.name, name_key(g.name), g.series, g.source, int(g.low_tg), g.status or "", g.visibility, g.note,
                json.dumps(g.xref, ensure_ascii=False), json.dumps(g.props), json.dumps(sorted(g.calc)), g.origin, now)
        if g.id is None:
            cur = self.con.execute(
                "INSERT INTO glasses(maker,name,name_key,series,source,low_tg,status,visibility,note,xref,props,calc,"
                "origin,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
            g.id = cur.lastrowid
        else:
            self.con.execute(
                "UPDATE glasses SET maker=?,name=?,name_key=?,series=?,source=?,low_tg=?,status=?,visibility=?,note=?,"
                "xref=?,props=?,calc=?,origin=?,updated=? WHERE id=?", vals + (g.id,))
        if commit:
            self.con.commit()

    def delete(self, g):
        self.log("", g, "削除", {"props": g.props, "note": g.note})
        self.con.execute("DELETE FROM glasses WHERE id=?", (g.id,))
        self.con.commit()

    def log(self, origin, g, action, detail):
        self.con.execute("INSERT INTO history(at,origin,maker,name,action,detail) VALUES(?,?,?,?,?,?)", (
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), origin, g.maker, g.name, action,
            json.dumps(detail, ensure_ascii=False)))

    def history(self, limit=2000):
        return self.con.execute(
            "SELECT at,origin,maker,name,action,detail FROM history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    # ---- 取り込み
    def plan(self, incoming):
        """取り込み前の差分。[(種別, 新Glass or None, 既存Glass or None, 差分)]

        種別: 新規 / 変更 / 公式化 / 同一 / 消失
        """
        current = {g.key: g for g in self.all()}
        rows, seen = [], set()
        for g in incoming:
            if g.key in seen:
                continue
            seen.add(g.key)
            old = current.get(g.key)
            if old is None:
                rows.append(("新規", g, None, {k: (None, v) for k, v in g.props.items()}))
                continue
            d = diff_props(old, g)
            if old.source == "user" and g.source != "user":
                rows.append(("公式化", g, old, d))
            elif d or new_status(old, g) != old.status or any(old.xref.get(m) != v for m, v in g.xref.items()):
                rows.append(("変更", g, old, d))
            else:
                rows.append(("同一", g, old, d))
        groups = {g.group for g in incoming}
        for k, old in current.items():
            if old.group in groups and k not in seen and old.source == "catalog" and not inactive(old):
                rows.append(("消失", None, old, {}))
        return rows

    def apply(self, rows, origin=""):
        """planの行を反映。変更前にDBをバックアップする。途中で失敗したら全て取り消す"""
        self.backup()
        try:
            for kind, new, old, d in rows:
                if kind == "新規":
                    new.origin = new.origin or origin
                    self.save(new, commit=False)
                    self.log(origin, new, kind, {})
                elif kind in ("変更", "公式化"):
                    for k, (_, v) in d.items():
                        if v is None:
                            old.props.pop(k, None)
                            old.calc.discard(k)
                            continue
                        old.props[k] = v
                        (old.calc.add if k in new.calc else old.calc.discard)(k)
                    if kind == "公式化":
                        old.source = "catalog"
                        old.name = new.name
                    old.status = new_status(old, new)
                    old.series = new.series or old.series
                    old.xref.update(new.xref)
                    old.origin = origin or old.origin
                    self.save(old, commit=False)
                    self.log(origin, old, kind, {k: list(v) for k, v in d.items()})
                elif kind == "消失":
                    old.status = "廃止"
                    self.save(old, commit=False)
                    self.log(origin, old, "廃止", {})
            self.con.commit()
        except Exception:
            self.con.rollback()
            raise

    def backup(self, keep=20):
        folder = os.path.join(os.path.dirname(os.path.abspath(self.path)), "backup")
        if not os.path.isdir(folder):
            os.makedirs(folder)
        dst = os.path.join(folder, datetime.datetime.now().strftime("glass_%Y%m%d_%H%M%S_%f.db"))
        self.con.commit()
        shutil.copy2(self.path, dst)
        for f in sorted(x for x in os.listdir(folder) if x.startswith("glass_") and x.endswith(".db"))[:-keep]:
            os.remove(os.path.join(folder, f))
        return dst

    # ---- 設定
    def get_setting(self, key, default=None):
        r = self.con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self, key, value):
        self.con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))
        self.con.commit()


def hidden_by_rule(glasses, compat=True):
    """Excel版の「表示する行」判定。非表示にするidの集合を返す。

    HOYA : MC-/MP-材、分類Ref.、"-W"付きの後継がある硝材は出さない
    OHARA: HOYAに同等品（括弧なしの対応表記載）がある硝材は出さない = コンパチ材はHOYAで表示
    他社 : 同上（表示中のHOYA材に限る）
    CDGM : アニール速度違いの "-25" は基本品があれば出さない
    SCHOTT: 受注品(Inquiry)は出さない
    共通 : 廃止材は出さない
    """
    hoya = {name_key(g.name) for g in glasses if g.maker == "HOYA"}
    covered = {name_key(g.xref.get("OHARA", "")) for g in glasses if g.maker == "HOYA" and not inactive(g)}
    out = set()
    for g in glasses:
        k = name_key(g.name)
        if inactive(g):
            out.add(g.id)
        elif g.maker == "HOYA" and ("MC-" in k or "MP-" in k or k + "-W" in hoya):
            out.add(g.id)
        elif compat and g.maker == "OHARA" and k in covered:
            out.add(g.id)
    cdgm = {name_key(g.name) for g in glasses if g.maker == "CDGM" and not inactive(g)}
    covered = {(m, name_key(v)) for g in glasses if g.maker == "HOYA" and g.id not in out for m, v in g.xref.items()}
    for g in glasses:
        k = name_key(g.name)
        if g.maker in ("HOYA", "OHARA"):
            continue
        if (compat and (g.maker, k) in covered) or (g.maker == "CDGM" and k.endswith("-25") and k[:-3] in cdgm) or (
                g.status == "Inquiry"):
            out.add(g.id)
    return out
