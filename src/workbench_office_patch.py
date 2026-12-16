"""Office 原本 (.docx / .pptx / .xlsx) への書式保持・アンカー基準の決定的局所パッチ。

- `src/workbench.py` の抽出器（`_extract_docx_text` / `_extract_pptx_text` / `_extract_xlsx_text`）と
  同じ走査順・同じ文字表現で原文を再構築し、各文字がどの段落・セルの何文字目に由来するか
  （provenance）を 1 文字単位で追跡する。抽出後の `sanitize_xml_text` / `strip` / `splitlines` も
  同一手順で再現するため、PPTX の `\\x0b`（ソフト改行）や Word の `w:br` で 1 段落が複数行に
  分かれても、ReviewFinding の 1 始まり行番号と `match_start..match_end` が原本要素と 1 対 1 で対応する。
- 再構築した行が案件の原文 (original_document) と 1 行でも一致しない場合は、位置ずれによる誤適用を
  防ぐため行単位の指摘を一切適用せず unmapped として報告する。
- 文書全体の find/replace は行わない。採用済み指摘の文字範囲だけを run / セル単位で置換し、
  段落スタイル・配置・画像・図形・グラフ・スライドマスター・非対象 run には触れない。
- Excel は openpyxl で読込→保存すると図形・スパークライン・数式キャッシュ値などを失うため、
  OOXML パッケージを直接編集し、対象セル・共有文字列・書式以外のパーツをバイト単位で保持する。
"""

from __future__ import annotations

import copy
import io
import logging
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from src.workbench import ReviewFinding

logger = logging.getLogger(__name__)

MAX_PATCH_INPUT_BYTES = 10 * 1024 * 1024  # 10 MB（アップロード上限と同一）
MAX_UNCOMPRESSED_ZIP_BYTES = 50 * 1024 * 1024  # 50 MB (ZIP bomb 対策)
MAX_EXCEL_ROWS_PER_SHEET = 2_000
MAX_EXCEL_SCAN_ROWS = 10_000
MAX_EXCEL_COLS = 100
MAX_EXCEL_TOTAL_CELLS = 200_000
EXCEL_MAX_CELL_CHARS = 32_767  # Excel の 1 セル文字数上限（超過すると Excel が修復・切り捨てを行う）

OFFICE_MEDIA_TYPES: dict[str, str] = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
DOC_LEVEL_HEADING = "審査追記・確認済み事項"
XLSX_NOTES_SHEET_TITLE = "審査追記メモ"

# OOXML へ書き込む文字列から除去する XML 非互換文字（孤立サロゲートを含む）
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
# src.workbench.sanitize_xml_text と同一の除去対象（抽出テキスト再現用）
_EXTRACT_ILLEGAL_CONTROL_RE = re.compile(r"[\x00-\x08\x0c\x0e-\x1f\x7f\ufffe\uffff]")
_INLINE_BREAK_RE = re.compile(r"[\n\x85\u2028\u2029]+")
# str.splitlines() が行境界とみなす文字
_LINE_BOUNDARIES = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
# Excel の数式インジェクション（CSV/DDE injection）を誘発する先頭文字
_FORMULA_TRIGGER_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_TargetStatus = Literal["ok", "formula", "unmapped"]
# 1 文字 = (文字, (パッチ対象インデックス, 対象テキスト内オフセット) | None)。None は見出し等の合成文字。
_PChar = tuple[str, tuple[int, int] | None]


@dataclass(frozen=True, slots=True)
class OfficePatchResult:
    """書式保持パッチの結果と、指摘ごとの適用・未適用理由。"""

    patched_bytes: bytes
    ext: str
    media_type: str
    patched_finding_ids: list[str] = field(default_factory=list)
    conflicted_finding_ids: list[str] = field(default_factory=list)
    skipped_formula_finding_ids: list[str] = field(default_factory=list)
    unmapped_finding_ids: list[str] = field(default_factory=list)
    appended_notes: int = 0


# ---------------------------------------------------------------------------
# 安全性チェック・文字列サニタイズ
# ---------------------------------------------------------------------------


def _check_ooxml_zip_safety(raw: bytes) -> None:
    """OOXML (.docx/.pptx/.xlsx) の展開後サイズを検査し ZIP bomb を拒否する。"""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            total_uncompressed = sum(info.file_size for info in zf.infolist())
    except zipfile.BadZipFile as exc:
        raise ValueError("破損した Office ファイルです（有効な ZIP 構造ではありません）。") from exc
    if total_uncompressed > MAX_UNCOMPRESSED_ZIP_BYTES:
        raise ValueError("ファイルの展開後サイズが安全上限（50MB）を超えています。")


def _normalize_breaks(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x0b", "\n")


def _inline_xml_text(text: str) -> str:
    """段落内 run へ書き込む置換文字列（改行は空白へ畳み、XML 非互換文字を除去）。"""
    return _XML_ILLEGAL_RE.sub("", _INLINE_BREAK_RE.sub(" ", _normalize_breaks(text)))


def _block_xml_text(text: str) -> str:
    """段落・セル全体として書き込む文字列（改行は保持し、XML 非互換文字を除去）。"""
    return _XML_ILLEGAL_RE.sub("", _normalize_breaks(text))


def _effective_replacement(finding: ReviewFinding) -> str:
    """apply_accepted_findings_to_document と同一の置換文字列決定規則。"""
    if finding.custom_replacement is not None and finding.custom_replacement.strip():
        return finding.custom_replacement.strip()
    return (finding.suggested_replacement or "").strip()


# ---------------------------------------------------------------------------
# provenance 付き文字列操作（抽出器・sanitize_xml_text・strip・splitlines の忠実な再現）
# ---------------------------------------------------------------------------


def _pchars(text: str, target: int | None) -> list[_PChar]:
    if target is None:
        return [(ch, None) for ch in text]
    return [(ch, (target, offset)) for offset, ch in enumerate(text)]


def _ptext(chars: list[_PChar]) -> str:
    return "".join(ch for ch, _ in chars)


def _pstrip(chars: list[_PChar]) -> list[_PChar]:
    """str.strip() と同じ空白判定 (str.isspace) で前後を除去する。"""
    start, end = 0, len(chars)
    while start < end and chars[start][0].isspace():
        start += 1
    while end > start and chars[end - 1][0].isspace():
        end -= 1
    return chars[start:end]


def _pjoin(parts: list[list[_PChar]], separator: str) -> list[_PChar]:
    joined: list[_PChar] = []
    for index, part in enumerate(parts):
        if index:
            joined.extend(_pchars(separator, None))
        joined.extend(part)
    return joined


def _preplace(chars: list[_PChar], old: str, new: str) -> list[_PChar]:
    return [(new if ch == old else ch, src) for ch, src in chars]


def _psanitize(chars: list[_PChar]) -> list[_PChar]:
    """src.workbench.sanitize_xml_text と同一手順（\\x0b→\\n、\\r\\n→\\n、\\r→\\n、制御文字除去）。"""
    step = _preplace(chars, "\x0b", "\n")
    collapsed: list[_PChar] = []
    index = 0
    while index < len(step):
        ch, src = step[index]
        if ch == "\r" and index + 1 < len(step) and step[index + 1][0] == "\n":
            collapsed.append(("\n", src))
            index += 2
            continue
        collapsed.append((ch, src))
        index += 1
    collapsed = _preplace(collapsed, "\r", "\n")
    return [(ch, src) for ch, src in collapsed if not _EXTRACT_ILLEGAL_CONTROL_RE.match(ch)]


def _psplitlines(chars: list[_PChar]) -> list[list[_PChar]]:
    """str.splitlines() と同じ行境界で分割する。"""
    lines: list[list[_PChar]] = []
    current: list[_PChar] = []
    index = 0
    while index < len(chars):
        ch = chars[index][0]
        if ch in _LINE_BOUNDARIES:
            lines.append(current)
            current = []
            if ch == "\r" and index + 1 < len(chars) and chars[index + 1][0] == "\n":
                index += 1
        else:
            current.append(chars[index])
        index += 1
    if current:
        lines.append(current)
    return lines


def _normalize_like_case(chars: list[_PChar]) -> list[_PChar]:
    """extract_text_from_bytes → create_review_case の正規化（sanitize+strip を 2 回）を再現する。"""
    return _pstrip(_psanitize(_pstrip(_psanitize(chars))))


# ---------------------------------------------------------------------------
# run 単位の局所置換計画（Word w:r / PowerPoint a:r 共通）
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Atom:
    """段落テキストを構成する最小要素（w:t / w:tab / a:r / a:br / a:fld など）。"""

    elem: Any
    text: str
    start: int
    kind: Literal["text", "removable", "blocked"]

    @property
    def end(self) -> int:
        return self.start + len(self.text)


@dataclass(slots=True)
class _AtomPlan:
    text_updates: list[tuple[_Atom, str]] = field(default_factory=list)
    removals: list[_Atom] = field(default_factory=list)
    new_text_anchor: tuple[_Atom, Literal["before", "after"], str] | None = None


def _plan_atom_splice(atoms: list[_Atom], start: int, end: int, replacement: str) -> _AtomPlan | None:
    """[start, end) を replacement に置き換える計画を立てる（対応付け不能なら None）。

    置換文字列は最初に重なるテキスト要素（=先頭 run の書式）へ入れ、末尾 run は重なり分だけ削り、
    中間 run は空にする。範囲外の run は一切変更しない。
    """
    if start < end:
        overlapped = [atom for atom in atoms if atom.start < end and atom.end > start]
        if not overlapped or any(atom.kind == "blocked" for atom in overlapped):
            return None
        plan = _AtomPlan()
        host = next((atom for atom in overlapped if atom.kind == "text"), None)
        for atom in overlapped:
            if atom.kind != "text":
                plan.removals.append(atom)
                continue
            local_start = max(start, atom.start) - atom.start
            local_end = min(end, atom.end) - atom.start
            inserted = replacement if atom is host else ""
            plan.text_updates.append((atom, atom.text[:local_start] + inserted + atom.text[local_end:]))
        if host is None and replacement:
            plan.new_text_anchor = (overlapped[0], "before", replacement)
        return plan

    if not replacement:
        return _AtomPlan()
    before = next((atom for atom in atoms if atom.start < start <= atom.end), None)
    at = next((atom for atom in atoms if atom.start <= start < atom.end), None)
    for candidate in (before, at):
        if candidate is not None and candidate.kind == "text":
            local = start - candidate.start
            return _AtomPlan(text_updates=[(candidate, candidate.text[:local] + replacement + candidate.text[local:])])
    if before is not None:
        return _AtomPlan(new_text_anchor=(before, "after", replacement))
    if at is not None:
        return _AtomPlan(new_text_anchor=(at, "before", replacement))
    return None


# ---------------------------------------------------------------------------
# パッチ対象（段落・セル）
# ---------------------------------------------------------------------------


class _PatchTarget:
    """抽出テキスト上の 1 段落 / 1 セルに対応する書き換え対象。"""

    broken: bool = False
    # 書き換え後テキストの最大文字数（None は制限なし）。Excel セルは 32,767 文字。
    max_text_chars: int | None = None
    # 段落内 run は改行を保持できないため False。Excel セル等のみ True。
    supports_multiline: bool = False

    def prepare(self, text: str) -> str:
        return _inline_xml_text(text)

    def display_length(self, prepared: str) -> int:
        """prepare 済み文字列が表示上何文字になるかを返す。"""
        return len(prepared)

    def current_text(self) -> str:
        raise NotImplementedError

    def classify(self, start: int, end: int) -> _TargetStatus:
        raise NotImplementedError

    def apply(self, start: int, end: int, replacement: str) -> None:
        raise NotImplementedError


_DOCX_RUN_TEXT_XPATH = "w:br | w:cr | w:noBreakHyphen | w:ptab | w:t | w:tab"


def iter_docx_physical_cells(row: Any) -> list[Any]:
    """Word 表の 1 行から物理セル（`w:tc`）を 1 回ずつ返す（`_extract_docx_text` と共通の走査規則）。

    python-docx の `row.cells` は横結合（gridSpan）のセルを同一 `_tc` でグリッド列数ぶん繰り返し、
    縦結合の継続セル（`vMerge` が restart 以外）では上段の起点セルを返すため、そのまま連結すると
    結合セルのテキストが論理グリッド位置ごとに重複出現する。同一行で既出の `_tc` と、この行に属さない
    （＝縦結合継続として上段から解決された）`_tc` を除外し、物理セル単位で 1 回だけ出力する。
    """
    seen: list[Any] = []
    cells: list[Any] = []
    for cell in row.cells:
        tc = cell._tc
        if any(tc is prior for prior in seen):
            continue
        seen.append(tc)
        if tc.getparent() is not row._tr or tc.vMerge == "continue":
            continue
        cells.append(cell)
    return cells


def _docx_atoms(p_elem: Any) -> list[_Atom]:
    """python-docx の CT_P.text と同じ順序・同じ文字表現で原子要素を列挙する。"""
    from docx.oxml.ns import qn

    run_tag = qn("w:r")
    text_tag = qn("w:t")
    atoms: list[_Atom] = []
    position = 0
    for inner in p_elem.xpath("w:r | w:hyperlink"):
        runs = [inner] if inner.tag == run_tag else list(inner.xpath("w:r"))
        for run in runs:
            for child in run.xpath(_DOCX_RUN_TEXT_XPATH):
                text = str(child)
                if not text:
                    continue
                atoms.append(_Atom(child, text, position, "text" if child.tag == text_tag else "removable"))
                position += len(text)
    return atoms


def _set_docx_text(t_elem: Any, text: str) -> None:
    from docx.oxml.ns import qn

    t_elem.text = text
    if len(text.strip()) < len(text):
        t_elem.set(qn("xml:space"), "preserve")


def _patch_paragraph_runs(p_elem: Any, local_start: int, local_end: int, replacement: str) -> bool:
    """Word 段落の run を書式保持のまま局所置換する（段落スタイル・配置・画像は変更しない）。"""
    from docx.oxml import OxmlElement

    plan = _plan_atom_splice(_docx_atoms(p_elem), local_start, local_end, replacement)
    if plan is None:
        return False
    for atom, new_text in plan.text_updates:
        _set_docx_text(atom.elem, new_text)
    if plan.new_text_anchor is not None:
        anchor, where, text = plan.new_text_anchor
        new_t = OxmlElement("w:t")
        _set_docx_text(new_t, text)
        if where == "before":
            anchor.elem.addprevious(new_t)
        else:
            anchor.elem.addnext(new_t)
    for atom in plan.removals:
        atom.elem.getparent().remove(atom.elem)
    return True


class _DocxParagraphTarget(_PatchTarget):
    def __init__(self, p_elem: Any) -> None:
        self.p_elem = p_elem

    def classify(self, start: int, end: int) -> _TargetStatus:
        if self.broken or _plan_atom_splice(_docx_atoms(self.p_elem), start, end, "x") is None:
            return "unmapped"
        return "ok"

    def apply(self, start: int, end: int, replacement: str) -> None:
        if not _patch_paragraph_runs(self.p_elem, start, end, replacement):
            raise ValueError("Word 段落への局所パッチに失敗しました。")


def _pptx_atoms(p_elem: Any) -> list[_Atom]:
    """python-pptx の _Paragraph.text と同じ順序（a:r / a:br=\\v / a:fld）で原子要素を列挙する。"""
    from pptx.oxml.ns import qn

    run_tag, br_tag, fld_tag, text_tag = qn("a:r"), qn("a:br"), qn("a:fld"), qn("a:t")
    atoms: list[_Atom] = []
    position = 0
    for child in p_elem.iterchildren():
        tag = child.tag
        kind: Literal["text", "removable", "blocked"]
        if tag == run_tag:
            t_elem = child.find(text_tag)
            text = (t_elem.text if t_elem is not None else "") or ""
            kind = "text"
        elif tag == br_tag:
            text = "\v"
            kind = "removable"
        elif tag == fld_tag:
            # スライド番号・日付などのフィールドは動的値のため書き換えない
            t_elem = child.find(text_tag)
            text = (t_elem.text if t_elem is not None else "") or ""
            kind = "blocked"
        else:
            continue
        if not text:
            continue
        atoms.append(_Atom(child, text, position, kind))
        position += len(text)
    return atoms


def _new_pptx_run_like(anchor_elem: Any, text: str) -> Any:
    """隣接 run の書式 (a:rPr) を複製した新規 a:r を作る。"""
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn

    run_tag = qn("a:r")
    template = next((sib for sib in anchor_elem.itersiblings(preceding=True) if sib.tag == run_tag), None)
    if template is None:
        template = next((sib for sib in anchor_elem.itersiblings() if sib.tag == run_tag), None)
    if template is not None:
        new_run = copy.deepcopy(template)
    else:
        new_run = parse_xml(f"<a:r {nsdecls('a')}><a:t/></a:r>")
        r_pr = anchor_elem.find(qn("a:rPr"))
        if r_pr is not None:
            new_run.insert(0, copy.deepcopy(r_pr))
    new_run.find(qn("a:t")).text = text
    return new_run


def _patch_pptx_paragraph_runs(p_elem: Any, local_start: int, local_end: int, replacement: str) -> bool:
    """PowerPoint 段落の run を書式保持のまま局所置換する（マスター・レイアウト・図形は変更しない）。"""
    from pptx.oxml.ns import qn

    plan = _plan_atom_splice(_pptx_atoms(p_elem), local_start, local_end, replacement)
    if plan is None:
        return False
    text_tag = qn("a:t")
    for atom, new_text in plan.text_updates:
        atom.elem.find(text_tag).text = new_text
    if plan.new_text_anchor is not None:
        anchor, where, text = plan.new_text_anchor
        new_run = _new_pptx_run_like(anchor.elem, text)
        if where == "before":
            anchor.elem.addprevious(new_run)
        else:
            anchor.elem.addnext(new_run)
    for atom in plan.removals:
        atom.elem.getparent().remove(atom.elem)
    return True


class _PptxParagraphTarget(_PatchTarget):
    def __init__(self, p_elem: Any) -> None:
        self.p_elem = p_elem

    def classify(self, start: int, end: int) -> _TargetStatus:
        if self.broken or _plan_atom_splice(_pptx_atoms(self.p_elem), start, end, "x") is None:
            return "unmapped"
        return "ok"

    def apply(self, start: int, end: int, replacement: str) -> None:
        if not _patch_pptx_paragraph_runs(self.p_elem, start, end, replacement):
            raise ValueError("PowerPoint 段落への局所パッチに失敗しました。")


# ---------------------------------------------------------------------------
# Excel: OOXML パッケージ（ZIP パーツ）レベルの局所編集
#   openpyxl での読込→保存は図形・テキストボックス・スパークライン等の extLst・動的配列メタデータ・
#   数式キャッシュ値を失うため使わない。対象セルの <c> / 共有文字列 <si> / 書式 <xf> だけを編集し、
#   それ以外のパーツはバイト単位でそのまま書き戻す。
# ---------------------------------------------------------------------------

_SML_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_DOC_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_REL_OFFICE_DOCUMENT = f"{_DOC_REL_NS}/officeDocument"
_REL_WORKSHEET = f"{_DOC_REL_NS}/worksheet"
_REL_SHARED_STRINGS = f"{_DOC_REL_NS}/sharedStrings"
_REL_STYLES = f"{_DOC_REL_NS}/styles"
_REL_TABLE = f"{_DOC_REL_NS}/table"
_WORKSHEET_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
_XML_SPACE_ATTR = "{http://www.w3.org/XML/1998/namespace}space"
# SpreadsheetML の文字列は _xHHHH_ をエスケープとして解釈するため、置換文字列中の同形を無害化する
# （先読みで下線だけを消費し、_x0041_x0042_ のような連続した同形も取りこぼさない）
_OOXML_ESCAPE_RE = re.compile(r"_(?=x[0-9A-Fa-f]{4}_)")
_OOXML_ESCAPED_UNDERSCORE = "_x005F_"


def _sml(tag: str) -> str:
    return f"{{{_SML_NS}}}{tag}"


def _parse_xml_part(blob: bytes) -> Any:
    """外部エンティティ・ネットワーク参照を無効化した安全なパーサで XML パーツを読む。"""
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
    return etree.fromstring(blob, parser)


def _resolve_part_target(source_part: str, target: str) -> str:
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_part), target))


def _rels_part_name(part: str) -> str:
    directory, name = posixpath.split(part)
    return posixpath.join(directory, "_rels", f"{name}.rels")


def _set_sml_text(t_elem: Any, text: str) -> None:
    t_elem.text = text
    if len(text.strip()) < len(text):
        t_elem.set(_XML_SPACE_ATTR, "preserve")


def _sml_string_atoms(item: Any) -> list[_Atom]:
    """<si> / <is> の表示テキスト要素（<t> と <r><t>）を openpyxl の Text.content と同順で列挙する。"""
    atoms: list[_Atom] = []
    position = 0
    for child in item:
        if child.tag == _sml("t"):
            t_elem = child
        elif child.tag == _sml("r"):
            t_elem = child.find(_sml("t"))
        else:
            continue  # ふりがな (rPh) などは表示テキストに含まれない
        if t_elem is None or not t_elem.text:
            continue
        atoms.append(_Atom(t_elem, t_elem.text, position, "text"))
        position += len(t_elem.text)
    return atoms


def _drop_empty_rich_runs(item: Any) -> None:
    """Excel は空 <t> を持つリッチテキスト run (<r>) を破損扱いするため除去し、空なら <t/> を残す。"""
    from lxml import etree

    for run in item.findall(_sml("r")):
        t_elem = run.find(_sml("t"))
        if t_elem is None or not t_elem.text:
            item.remove(run)
    if item.find(_sml("t")) is None and item.find(_sml("r")) is None:
        item.insert(0, etree.Element(_sml("t")))


def _insert_before_ext_lst(parent: Any, child: Any) -> None:
    """スキーマ順序（extLst は末尾）を守って子要素を追加する。"""
    ext_lst = parent.find(_sml("extLst"))
    if ext_lst is not None:
        ext_lst.addprevious(child)
    else:
        parent.append(child)


class _XlsxPackage:
    """xlsx の ZIP パーツを保持し、変更したパーツだけを再シリアライズして書き戻す。"""

    def __init__(self, raw: bytes) -> None:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            self._infos = zf.infolist()
            names = [info.filename for info in self._infos]
            if len(set(names)) != len(names):
                raise ValueError("重複したパーツを含む不正な Excel ファイルです。")
            self._blobs = {info.filename: zf.read(info.filename) for info in self._infos}
        self._trees: dict[str, Any] = {}
        self._dirty: set[str] = set()
        self._new_parts: dict[str, bytes] = {}
        self._derived_xfs: dict[tuple[int, bool, bool, bool], int] = {}
        self._bold_fonts: dict[int, int] = {}
        self._cell_cache: dict[tuple[str, str], Any] = {}
        self._table_headers: dict[str, set[tuple[int, int]]] = {}
        self._shared_items: list[Any] | None = None
        self._shared_ref_counts: dict[int, int] | None = None
        self.cells_modified = False

        root_rels = self.relationships("")
        self.workbook_path = next(
            (target for rel_type, target in root_rels.values() if rel_type == _REL_OFFICE_DOCUMENT),
            "xl/workbook.xml",
        )
        if self.workbook_path not in self._blobs:
            raise ValueError("Excel ブック本体（workbook.xml）が見つかりません。")
        workbook_rels = self.relationships(self.workbook_path)
        self.sheet_paths: dict[str, str] = {}
        sheets = self.tree(self.workbook_path).find(_sml("sheets"))
        for sheet in sheets.findall(_sml("sheet")) if sheets is not None else []:
            rel = workbook_rels.get(sheet.get(f"{{{_DOC_REL_NS}}}id", ""))
            if rel is not None and rel[0] == _REL_WORKSHEET and rel[1] in self._blobs:
                self.sheet_paths[sheet.get("name", "")] = rel[1]
        self.shared_strings_path = next(
            (t for rel_type, t in workbook_rels.values() if rel_type == _REL_SHARED_STRINGS and t in self._blobs),
            None,
        )
        self.styles_path = next(
            (t for rel_type, t in workbook_rels.values() if rel_type == _REL_STYLES and t in self._blobs),
            None,
        )

    def tree(self, part: str) -> Any:
        root = self._trees.get(part)
        if root is None:
            root = _parse_xml_part(self._blobs[part])
            self._trees[part] = root
        return root

    def mark_dirty(self, part: str) -> None:
        self._dirty.add(part)

    def relationships(self, part: str) -> dict[str, tuple[str, str]]:
        rels_path = _rels_part_name(part)
        if rels_path not in self._blobs:
            return {}
        result: dict[str, tuple[str, str]] = {}
        for rel in self.tree(rels_path).findall(f"{{{_PKG_REL_NS}}}Relationship"):
            if rel.get("TargetMode") == "External":
                continue
            result[rel.get("Id", "")] = (rel.get("Type", ""), _resolve_part_target(part, rel.get("Target", "")))
        return result

    def cell(self, sheet_name: str, row: int, column: int) -> Any:
        from openpyxl.utils import get_column_letter

        ref = f"{get_column_letter(column)}{row}"
        key = (sheet_name, ref)
        if key not in self._cell_cache:
            found = None
            part = self.sheet_paths.get(sheet_name)
            if part is not None:
                matches = self.tree(part).xpath(
                    "s:sheetData/s:row[@r=$row]/s:c[@r=$ref]",
                    namespaces={"s": _SML_NS},
                    row=str(row),
                    ref=ref,
                )
                found = matches[0] if len(matches) == 1 else None
            self._cell_cache[key] = found
        return self._cell_cache[key]

    def shared_string_items(self) -> list[Any]:
        if self._shared_items is None:
            if self.shared_strings_path is None:
                self._shared_items = []
            else:
                self._shared_items = self.tree(self.shared_strings_path).findall(_sml("si"))
        return self._shared_items

    def shared_string_ref_counts(self) -> dict[int, int]:
        """全ワークシートの共有文字列参照（t="s" セル）を数え、索引ごとの参照数を返す。"""
        if self._shared_ref_counts is None:
            counts: dict[int, int] = {}
            for part in self.sheet_paths.values():
                for value in self.tree(part).xpath("s:sheetData/s:row/s:c[@t='s']/s:v", namespaces={"s": _SML_NS}):
                    try:
                        index = int((value.text or "").strip())
                    except ValueError:
                        continue
                    counts[index] = counts.get(index, 0) + 1
            self._shared_ref_counts = counts
        return self._shared_ref_counts

    def own_shared_string(self, cell: Any, index: int) -> Any:
        """セル専用に書き換えてよい <si> を返す。

        このセルだけが参照する共有文字列はそのまま編集し（孤立 <si> を作らない）、他セルと共有している
        場合だけ複製して末尾へ追加し参照先を付け替える（他セルの表示は変更しない）。
        `count`（総参照数）と `uniqueCount`（<si> 数）は実データから再計算して常に整合させる。
        """
        if self.shared_strings_path is None:
            raise ValueError("共有文字列パーツが存在しません。")
        counts = self.shared_string_ref_counts()
        items = self.shared_string_items()
        if counts.get(index, 0) <= 1:
            self._sync_shared_string_counts()
            return items[index]
        root = self.tree(self.shared_strings_path)
        clone = copy.deepcopy(items[index])
        _insert_before_ext_lst(root, clone)
        items.append(clone)
        new_index = len(items) - 1
        cell.find(_sml("v")).text = str(new_index)
        counts[index] -= 1
        counts[new_index] = 1
        self._sync_shared_string_counts()
        return clone

    def _sync_shared_string_counts(self) -> None:
        if self.shared_strings_path is None:
            return
        root = self.tree(self.shared_strings_path)
        counts = self.shared_string_ref_counts()
        if root.get("count") is not None:
            root.set("count", str(sum(counts.values())))
        if root.get("uniqueCount") is not None:
            root.set("uniqueCount", str(len(self.shared_string_items())))
        self.mark_dirty(self.shared_strings_path)

    def table_header_cells(self, sheet_name: str) -> set[tuple[int, int]]:
        """テーブル（ListObject）の見出し・集計行セル（列名と同期が必要なため書き換え禁止）を返す。"""
        from openpyxl.utils import range_boundaries

        cached = self._table_headers.get(sheet_name)
        if cached is not None:
            return cached
        protected: set[tuple[int, int]] = set()
        part = self.sheet_paths.get(sheet_name)
        for rel_type, target in self.relationships(part).values() if part else []:
            if rel_type != _REL_TABLE or target not in self._blobs:
                continue
            table = self.tree(target)
            try:
                min_col, min_row, max_col, max_row = range_boundaries(table.get("ref", ""))
                header_rows = int(table.get("headerRowCount", "1") or 0)
                totals_rows = int(table.get("totalsRowCount", "0") or 0)
            except TypeError, ValueError:
                continue
            rows = list(range(min_row, min_row + max(header_rows, 0)))
            rows += list(range(max_row - max(totals_rows, 0) + 1, max_row + 1))
            for row in rows:
                for column in range(min_col, max_col + 1):
                    protected.add((row, column))
        self._table_headers[sheet_name] = protected
        return protected

    def derive_xf(self, base_index: int, *, quote_prefix: bool = False, wrap: bool = False, bold: bool = False) -> int:
        """既存の cellXfs 書式を複製し、引用符接頭辞・折返し・太字だけを加えた書式番号を返す。"""
        from lxml import etree

        if not (quote_prefix or wrap or bold) or self.styles_path is None:
            return base_index
        styles = self.tree(self.styles_path)
        cell_xfs = styles.find(_sml("cellXfs"))
        xfs = cell_xfs.findall(_sml("xf")) if cell_xfs is not None else []
        if not xfs:
            return base_index
        if not 0 <= base_index < len(xfs):
            base_index = 0
        key = (base_index, quote_prefix, wrap, bold)
        if key in self._derived_xfs:
            return self._derived_xfs[key]
        clone = copy.deepcopy(xfs[base_index])
        if quote_prefix:
            clone.set("quotePrefix", "1")
        if wrap:
            alignment = clone.find(_sml("alignment"))
            if alignment is None:
                alignment = etree.Element(_sml("alignment"))
                clone.insert(0, alignment)
            alignment.set("wrapText", "1")
            alignment.set("vertical", "top")
            clone.set("applyAlignment", "1")
        if bold:
            font_id = self._bold_font(int(clone.get("fontId", "0") or 0))
            if font_id is not None:
                clone.set("fontId", str(font_id))
                clone.set("applyFont", "1")
        cell_xfs.append(clone)
        cell_xfs.set("count", str(len(xfs) + 1))
        self.mark_dirty(self.styles_path)
        self._derived_xfs[key] = len(xfs)
        return len(xfs)

    def _bold_font(self, font_id: int) -> int | None:
        from lxml import etree

        if font_id in self._bold_fonts:
            return self._bold_fonts[font_id]
        fonts = self.tree(self.styles_path).find(_sml("fonts"))
        font_list = fonts.findall(_sml("font")) if fonts is not None else []
        if not font_list:
            return None
        clone = copy.deepcopy(font_list[font_id] if 0 <= font_id < len(font_list) else font_list[0])
        if clone.find(_sml("b")) is None:
            clone.insert(0, etree.Element(_sml("b")))
        fonts.append(clone)
        fonts.set("count", str(len(font_list) + 1))
        self._bold_fonts[font_id] = len(font_list)
        return len(font_list)

    def ensure_quote_prefix(self, cell: Any, sheet_part: str) -> None:
        """数式インジェクション対策として、セルの書式に quotePrefix を付与する。"""
        base_index = int(cell.get("s", "0") or 0)
        if self.styles_path is not None:
            cell_xfs = self.tree(self.styles_path).find(_sml("cellXfs"))
            xfs = cell_xfs.findall(_sml("xf")) if cell_xfs is not None else []
            if 0 <= base_index < len(xfs) and xfs[base_index].get("quotePrefix") in ("1", "true"):
                return
        new_index = self.derive_xf(base_index, quote_prefix=True)
        if new_index != base_index:
            cell.set("s", str(new_index))
            self.mark_dirty(sheet_part)

    def add_notes_sheet(self, base_title: str, notes: list[tuple[str, str]]) -> None:
        """審査追記メモ用のワークシートをパッケージへ追加する（既存シートは変更しない）。"""
        from lxml import etree

        workbook = self.tree(self.workbook_path)
        sheets = workbook.find(_sml("sheets"))
        if sheets is None:
            raise ValueError("Excel ブックのシート一覧が見つかりません。")
        existing_sheets = sheets.findall(_sml("sheet"))
        title = _unique_sheet_title([s.get("name", "") for s in existing_sheets], base_title)

        workbook_dir = posixpath.dirname(self.workbook_path)
        taken = set(self._blobs) | set(self._new_parts)
        index = 1
        while posixpath.join(workbook_dir, "worksheets", f"sheet{index}.xml") in taken:
            index += 1
        part = posixpath.join(workbook_dir, "worksheets", f"sheet{index}.xml")

        worksheet = etree.Element(_sml("worksheet"), nsmap={None: _SML_NS})
        cols = etree.SubElement(worksheet, _sml("cols"))
        etree.SubElement(cols, _sml("col"), min="1", max="1", width="14", customWidth="1")
        etree.SubElement(cols, _sml("col"), min="2", max="2", width="100", customWidth="1")
        sheet_data = etree.SubElement(worksheet, _sml("sheetData"))
        rows: list[tuple[str, str, bool]] = [("指摘ID", DOC_LEVEL_HEADING, True)]
        rows += [(finding_id, note, False) for finding_id, note in notes]
        for row_number, (left, right, is_header) in enumerate(rows, 1):
            row = etree.SubElement(sheet_data, _sml("row"), r=str(row_number))
            for column_letter, text in (("A", left), ("B", right)):
                safe = _OOXML_ESCAPE_RE.sub(_OOXML_ESCAPED_UNDERSCORE, _block_xml_text(text))
                if not safe:
                    continue
                cell = etree.SubElement(row, _sml("c"), r=f"{column_letter}{row_number}", t="inlineStr")
                style = self.derive_xf(
                    0,
                    bold=is_header,
                    wrap=not is_header and column_letter == "B",
                    quote_prefix=safe.startswith(_FORMULA_TRIGGER_PREFIXES),
                )
                if style:
                    cell.set("s", str(style))
                _set_sml_text(etree.SubElement(etree.SubElement(cell, _sml("is")), _sml("t")), safe)
        self._new_parts[part] = etree.tostring(worksheet, xml_declaration=True, encoding="UTF-8", standalone=True)

        rels_part = _rels_part_name(self.workbook_path)
        rels_root = self.tree(rels_part)
        rel_ids = {rel.get("Id") for rel in rels_root}
        rel_number = 1
        while f"rId{rel_number}" in rel_ids:
            rel_number += 1
        rel_id = f"rId{rel_number}"
        relative_target = part[len(workbook_dir) + 1 :] if workbook_dir else part
        etree.SubElement(
            rels_root,
            f"{{{_PKG_REL_NS}}}Relationship",
            Id=rel_id,
            Type=_REL_WORKSHEET,
            Target=relative_target,
        )
        sheet_ids = [int(s.get("sheetId", "0") or 0) for s in existing_sheets]
        new_sheet = etree.SubElement(sheets, _sml("sheet"), name=title, sheetId=str(max(sheet_ids, default=0) + 1))
        new_sheet.set(f"{{{_DOC_REL_NS}}}id", rel_id)
        content_types = self.tree("[Content_Types].xml")
        etree.SubElement(
            content_types,
            f"{{{_CONTENT_TYPES_NS}}}Override",
            PartName=f"/{part}",
            ContentType=_WORKSHEET_CONTENT_TYPE,
        )
        self.mark_dirty(rels_part)
        self.mark_dirty(self.workbook_path)
        self.mark_dirty("[Content_Types].xml")

    def _ensure_full_calc_on_load(self) -> None:
        """変更セルを参照する数式のキャッシュ値を Excel が開いた時点で再計算させる。"""
        from lxml import etree

        workbook = self.tree(self.workbook_path)
        calc = workbook.find(_sml("calcPr"))
        if calc is None:
            calc = etree.Element(_sml("calcPr"))
            anchor = next(
                (
                    workbook.find(_sml(tag))
                    for tag in ("definedNames", "externalReferences", "functionGroups", "sheets")
                    if workbook.find(_sml(tag)) is not None
                ),
                None,
            )
            if anchor is not None:
                anchor.addnext(calc)
            else:
                workbook.append(calc)
        calc.set("fullCalcOnLoad", "1")
        self.mark_dirty(self.workbook_path)

    def save(self) -> bytes:
        from lxml import etree

        if self.cells_modified:
            self._ensure_full_calc_on_load()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in self._infos:
                if info.filename in self._dirty:
                    data = etree.tostring(
                        self._trees[info.filename].getroottree(),
                        xml_declaration=True,
                        encoding="UTF-8",
                        standalone=True,
                    )
                else:
                    data = self._blobs[info.filename]
                fresh = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                fresh.compress_type = info.compress_type
                fresh.external_attr = info.external_attr
                zout.writestr(fresh, data)
            for name, data in self._new_parts.items():
                fresh = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                fresh.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(fresh, data)
        return buffer.getvalue()


class _XlsxCellTarget(_PatchTarget):
    """抽出テキスト上の 1 セル。文字列セル（共有文字列 / インライン文字列）だけを書き換える。"""

    max_text_chars = EXCEL_MAX_CELL_CHARS
    supports_multiline = True

    def __init__(self, package: _XlsxPackage, sheet_name: str, row: int, column: int, display_text: str) -> None:
        self.package = package
        self.sheet_name = sheet_name
        self.row = row
        self.column = column
        self.display_text = display_text
        self.broken = sheet_name not in package.sheet_paths
        self._owned_string: Any | None = None

    def prepare(self, text: str) -> str:
        return _OOXML_ESCAPE_RE.sub(_OOXML_ESCAPED_UNDERSCORE, _block_xml_text(text))

    def display_length(self, prepared: str) -> int:
        # _x005F_ は Excel 上で 1 文字の「_」として表示される
        return len(prepared.replace(_OOXML_ESCAPED_UNDERSCORE, "_"))

    def current_text(self) -> str:
        return self.display_text

    def _string_item(self, cell: Any) -> tuple[str, Any] | None:
        cell_type = cell.get("t", "n")
        if cell_type == "inlineStr":
            item = cell.find(_sml("is"))
            return ("inline", item) if item is not None else None
        if cell_type == "s":
            try:
                index = int((cell.findtext(_sml("v")) or "").strip())
            except ValueError:
                return None
            items = self.package.shared_string_items()
            return ("shared", items[index]) if 0 <= index < len(items) else None
        return None

    def classify(self, start: int, end: int) -> _TargetStatus:
        cell = None if self.broken else self.package.cell(self.sheet_name, self.row, self.column)
        if cell is None:
            return "unmapped"
        if cell.find(_sml("f")) is not None or cell.get("t") == "str":
            return "formula"
        located = self._string_item(cell)
        if located is None:
            return "unmapped"
        atoms = _sml_string_atoms(located[1])
        plain = "".join(atom.text for atom in atoms)
        if plain.startswith("="):
            # 数式表記の値は決して上書きしない
            return "formula"
        if (
            plain != self.display_text
            or (self.row, self.column) in self.package.table_header_cells(self.sheet_name)
            or not 0 <= start <= end <= len(plain)
            or _plan_atom_splice(atoms, start, end, "x") is None
        ):
            return "unmapped"
        return "ok"

    def apply(self, start: int, end: int, replacement: str) -> None:
        cell = self.package.cell(self.sheet_name, self.row, self.column)
        sheet_part = self.package.sheet_paths[self.sheet_name]
        located = self._string_item(cell)
        if located is None:
            raise ValueError("Excel セルの文字列を特定できませんでした。")
        kind, item = located
        if kind == "shared":
            if self._owned_string is None:
                self._owned_string = self.package.own_shared_string(cell, int(cell.findtext(_sml("v"))))
            item = self._owned_string
        for phonetic in item.findall(_sml("rPh")):
            # ふりがなの文字範囲は置換後に不整合となるため対象セルからのみ除去する
            item.remove(phonetic)
        plan = _plan_atom_splice(_sml_string_atoms(item), start, end, replacement)
        if plan is None or plan.new_text_anchor is not None:
            raise ValueError("Excel セルへの局所パッチに失敗しました。")
        for atom, new_text in plan.text_updates:
            _set_sml_text(atom.elem, new_text)
        _drop_empty_rich_runs(item)
        self.package.mark_dirty(sheet_part)
        self.package.cells_modified = True
        if "".join(atom.text for atom in _sml_string_atoms(item)).startswith(_FORMULA_TRIGGER_PREFIXES):
            self.package.ensure_quote_prefix(cell, sheet_part)


# ---------------------------------------------------------------------------
# 形式別セッション（抽出の再構築・パッチ対象登録・追記・保存）
# ---------------------------------------------------------------------------


class _OfficeSession:
    ext: str = ""

    def __init__(self) -> None:
        self.targets: list[_PatchTarget] = []
        self.lines: list[list[_PChar]] = []

    def _add_target(self, target: _PatchTarget) -> int:
        self.targets.append(target)
        return len(self.targets) - 1

    def append_notes(self, notes: list[tuple[str, str]]) -> int:
        raise NotImplementedError

    def save(self) -> bytes:
        raise NotImplementedError


class _DocxSession(_OfficeSession):
    """`_extract_docx_text` と同じ本文順（段落 → 表 `[表 N]` + 行）で再構築する。

    `dedupe_merged_cells=False` は結合セルを論理グリッド位置ごとに重複出力していた旧抽出器の再現で、
    旧形式で作成済みの案件原文と行を対応付けるためだけに使う（重複出現は別名参照として衝突判定する）。
    """

    ext = ".docx"

    def __init__(self, raw: bytes, *, dedupe_merged_cells: bool = True) -> None:
        super().__init__()
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        self._doc = Document(io.BytesIO(raw))
        self._paragraph_index: dict[Any, int] = {}
        extractor_lines: list[list[_PChar]] = []
        table_count = 0
        body = self._doc.element.body
        if body is not None:
            for child in body.iterchildren():
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    chars = _pstrip(self._paragraph_chars(Paragraph(child, self._doc)))
                    if chars:
                        extractor_lines.append(chars)
                elif tag == "tbl":
                    table = Table(child, self._doc)
                    table_rows: list[list[_PChar]] = []
                    for row in table.rows:
                        row_cells = iter_docx_physical_cells(row) if dedupe_merged_cells else list(row.cells)
                        cells = [self._cell_chars(cell) for cell in row_cells]
                        if any(cells):
                            table_rows.append(_pjoin(cells, " | "))
                    if table_rows:
                        table_count += 1
                        extractor_lines.append(_pchars(f"[表 {table_count}]", None))
                        extractor_lines.extend(table_rows)
        self.lines = _psplitlines(_normalize_like_case(_pjoin(extractor_lines, "\n")))

    def _paragraph_chars(self, paragraph: Any) -> list[_PChar]:
        text = paragraph.text
        p_elem = paragraph._p
        index = self._paragraph_index.get(p_elem)
        if index is None:
            target = _DocxParagraphTarget(p_elem)
            target.broken = "".join(atom.text for atom in _docx_atoms(p_elem)) != text
            index = self._add_target(target)
            self._paragraph_index[p_elem] = index
        return _pchars(text, index)

    def _cell_chars(self, cell: Any) -> list[_PChar]:
        joined = _pjoin([self._paragraph_chars(p) for p in cell.paragraphs], "\n")
        cell_text = cell.text
        if _ptext(joined) != cell_text:
            joined = _pchars(cell_text, None)
        return _preplace(_pstrip(joined), "\n", " ")

    def append_notes(self, notes: list[tuple[str, str]]) -> int:
        heading = _inline_xml_text(DOC_LEVEL_HEADING)
        if self._has_style("Heading 2"):
            self._doc.add_heading(heading, level=2)
        else:
            self._doc.add_paragraph().add_run(heading).bold = True
        use_bullet = self._has_style("List Bullet")
        for finding_id, note in notes:
            body = _block_xml_text(f"[{finding_id}] {note}")
            if use_bullet:
                self._doc.add_paragraph(body, style="List Bullet")
            else:
                self._doc.add_paragraph(f"- {body}")
        return len(notes)

    def _has_style(self, name: str) -> bool:
        try:
            self._doc.styles[name]
        except KeyError:
            return False
        return True

    def save(self) -> bytes:
        buffer = io.BytesIO()
        self._doc.save(buffer)
        return buffer.getvalue()


class _PptxSession(_OfficeSession):
    """`_extract_pptx_text` と同じスライド順・図形再帰順で再構築する。"""

    ext = ".pptx"

    def __init__(self, raw: bytes) -> None:
        super().__init__()
        from pptx import Presentation

        self._prs = Presentation(io.BytesIO(raw))
        self._paragraph_index: dict[Any, int] = {}
        extractor_lines: list[list[_PChar]] = []
        for slide_index, slide in enumerate(self._prs.slides, 1):
            slide_lines: list[list[_PChar]] = []
            for shape in slide.shapes:
                self._walk_shape(shape, slide_lines)
            if slide_lines:
                extractor_lines.append(_pchars(f"## [スライド {slide_index}]", None))
                extractor_lines.extend(slide_lines)
                extractor_lines.append([])
        self.lines = _psplitlines(_normalize_like_case(_pstrip(_pjoin(extractor_lines, "\n"))))

    def _paragraph_chars(self, paragraph: Any) -> list[_PChar]:
        text = paragraph.text
        p_elem = paragraph._p
        index = self._paragraph_index.get(p_elem)
        if index is None:
            target = _PptxParagraphTarget(p_elem)
            target.broken = "".join(atom.text for atom in _pptx_atoms(p_elem)) != text
            index = self._add_target(target)
            self._paragraph_index[p_elem] = index
        return _pchars(text, index)

    def _walk_shape(self, shape: object, lines: list[list[_PChar]]) -> None:
        if getattr(shape, "has_text_frame", False):
            for paragraph in shape.text_frame.paragraphs:  # type: ignore[attr-defined]
                chars = _pstrip(self._paragraph_chars(paragraph))
                if chars:
                    lines.append(chars)
        if getattr(shape, "has_table", False):
            for row in shape.table.rows:  # type: ignore[attr-defined]
                cells = [self._cell_chars(cell) for cell in row.cells]
                if any(cells):
                    lines.append(_pjoin(cells, " | "))
        nested = getattr(shape, "shapes", None)
        if nested is not None:
            for child_shape in nested:
                self._walk_shape(child_shape, lines)

    def _cell_chars(self, cell: Any) -> list[_PChar]:
        joined = _pjoin([self._paragraph_chars(p) for p in cell.text_frame.paragraphs], "\n")
        cell_text = cell.text
        if _ptext(joined) != cell_text:
            joined = _pchars(cell_text, None)
        return _preplace(_pstrip(joined), "\n", " ")

    def _pick_notes_layout(self) -> Any:
        from pptx.enum.shapes import PP_PLACEHOLDER

        layouts = list(self._prs.slide_layouts)
        if not layouts:
            raise ValueError("スライドレイアウトが存在しないため追記スライドを作成できません。")
        title_types = {PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE}
        body_types = {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT}

        def _has_title_and_body(layout: Any) -> bool:
            types = {ph.placeholder_format.type for ph in layout.placeholders}
            return bool(types & title_types) and bool(types & body_types)

        for layout in layouts:
            if (layout.name or "").strip().lower() == "title and content" and _has_title_and_body(layout):
                return layout
        for layout in layouts:
            if _has_title_and_body(layout):
                return layout
        for layout in layouts:
            if (layout.name or "").strip().lower() == "blank" or len(layout.placeholders) == 0:
                return layout
        return layouts[-1]

    def append_notes(self, notes: list[tuple[str, str]]) -> int:
        from pptx.enum.shapes import PP_PLACEHOLDER
        from pptx.enum.text import MSO_AUTO_SIZE

        slide = self._prs.slides.add_slide(self._pick_notes_layout())
        title_shape = None
        body_shape = None
        for placeholder in slide.placeholders:
            ph_type = placeholder.placeholder_format.type
            if title_shape is None and ph_type in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE):
                title_shape = placeholder
            elif body_shape is None and ph_type in (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT):
                body_shape = placeholder
        keep = {id(shape._element) for shape in (title_shape, body_shape) if shape is not None}
        for placeholder in list(slide.placeholders):
            if id(placeholder._element) not in keep:
                # 追記スライドに空のプレースホルダー枠を残さない
                placeholder._element.getparent().remove(placeholder._element)

        width = int(self._prs.slide_width or 9_144_000)
        height = int(self._prs.slide_height or 6_858_000)
        if title_shape is None:
            title_shape = slide.shapes.add_textbox(
                int(width * 0.05), int(height * 0.04), int(width * 0.9), int(height * 0.14)
            )
        title_shape.text_frame.text = _inline_xml_text(DOC_LEVEL_HEADING)
        if body_shape is None:
            body_shape = slide.shapes.add_textbox(
                int(width * 0.05), int(height * 0.2), int(width * 0.9), int(height * 0.74)
            )
        frame = body_shape.text_frame
        frame.word_wrap = True
        for index, (finding_id, note) in enumerate(notes):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.text = _block_xml_text(f"[{finding_id}] {note}")
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        return len(notes)

    def save(self) -> bytes:
        buffer = io.BytesIO()
        self._prs.save(buffer)
        return buffer.getvalue()


class _XlsxSession(_OfficeSession):
    """`_extract_xlsx_text` と同じ読み取り（read_only + data_only）で行を再構築し、
    書き込みは OOXML パッケージを直接局所編集して数式・キャッシュ値・書式・結合・図形・グラフを保持する。"""

    ext = ".xlsx"

    def __init__(self, raw: bytes) -> None:
        super().__init__()
        from openpyxl import load_workbook

        self._package = _XlsxPackage(raw)
        view = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        try:
            extractor_lines = self._mirror_extract(view)
        finally:
            view.close()
        self.lines = _psplitlines(_normalize_like_case(_pstrip(_pjoin(extractor_lines, "\n"))))

    def _mirror_extract(self, view: Any) -> list[list[_PChar]]:
        lines: list[list[_PChar]] = []
        total_visited_cells = 0
        for sheet_name in view.sheetnames:
            ws = view[sheet_name]
            decl_rows = ws.max_row or 0
            decl_cols = ws.max_column or 0
            if decl_rows > MAX_EXCEL_SCAN_ROWS or decl_cols > MAX_EXCEL_COLS:
                raise ValueError(f"シート「{sheet_name}」の宣言範囲が安全上限を超えています。")
            if decl_rows * decl_cols > MAX_EXCEL_TOTAL_CELLS:
                raise ValueError(f"シート「{sheet_name}」のセル総数が安全上限を超えています。")

            sheet_lines: list[list[_PChar]] = []
            nonempty_rows = 0
            for row_offset, row in enumerate(ws.iter_rows(values_only=True)):
                if row_offset + 1 > MAX_EXCEL_SCAN_ROWS:
                    raise ValueError(f"シート「{sheet_name}」の走査行数が安全上限を超えています。")
                if len(row) > MAX_EXCEL_COLS:
                    raise ValueError(f"シート「{sheet_name}」の列数が安全上限を超えています。")
                total_visited_cells += len(row)
                if total_visited_cells > MAX_EXCEL_TOTAL_CELLS:
                    raise ValueError("ワークブックの総セル走査数が安全上限を超えています。")
                cells: list[list[_PChar]] = []
                for col_offset, value in enumerate(row):
                    if value is None:
                        continue
                    display = str(value)
                    if not display.strip():
                        continue
                    # iter_rows() は A1 起点で行・列を欠番なく返すため、位置から座標を復元できる
                    index = self._add_target(
                        _XlsxCellTarget(self._package, sheet_name, row_offset + 1, col_offset + 1, display)
                    )
                    cells.append(_pstrip(_pchars(display, index)))
                if cells:
                    nonempty_rows += 1
                    if nonempty_rows > MAX_EXCEL_ROWS_PER_SHEET:
                        raise ValueError(f"シート「{sheet_name}」の有効行数が上限を超えています。")
                    sheet_lines.append(_pjoin(cells, " | "))
            if sheet_lines:
                lines.append(_pchars(f"## [シート: {sheet_name}]", None))
                lines.extend(sheet_lines)
                lines.append([])
        return lines

    def append_notes(self, notes: list[tuple[str, str]]) -> int:
        self._package.add_notes_sheet(XLSX_NOTES_SHEET_TITLE, notes)
        return len(notes)

    def save(self) -> bytes:
        return self._package.save()


def _unique_sheet_title(existing: list[str], base: str) -> str:
    """大文字小文字を区別しない Excel のシート名衝突を避けた名前を返す。"""
    lowered = {name.lower() for name in existing}
    if base.lower() not in lowered:
        return base
    for suffix in range(2, 1000):
        candidate = f"{base} ({suffix})"
        if candidate.lower() not in lowered:
            return candidate
    raise ValueError("追記用シート名を確保できませんでした。")


def _open_session(ext: str, raw_bytes: bytes) -> _OfficeSession:
    if ext == ".docx":
        return _DocxSession(raw_bytes)
    if ext == ".pptx":
        return _PptxSession(raw_bytes)
    return _XlsxSession(raw_bytes)


# ---------------------------------------------------------------------------
# 指摘 → 原本要素の対応付けと適用
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _PlannedEdit:
    finding_id: str
    claim_start: int
    claim_end: int
    op_start: int
    op_end: int
    text: str


def _resolve_target_span(line_chars: list[_PChar], start: int, end: int) -> tuple[int, int, int] | None:
    """行内の文字範囲を (パッチ対象, 対象内開始, 対象内終了) へ写像する（区切り記号を跨ぐ場合は None）。"""
    if start == end:
        if start > 0 and line_chars[start - 1][1] is not None:
            target, offset = line_chars[start - 1][1]
            return target, offset + 1, offset + 1
        if start < len(line_chars) and line_chars[start][1] is not None:
            target, offset = line_chars[start][1]
            return target, offset, offset
        return None
    sources = [src for _, src in line_chars[start:end]]
    if any(src is None for src in sources):
        return None
    targets = {src[0] for src in sources if src is not None}
    if len(targets) != 1:
        return None
    offsets = [src[1] for src in sources if src is not None]
    if any(later <= earlier for earlier, later in zip(offsets, offsets[1:])):
        return None
    return targets.pop(), offsets[0], offsets[-1] + 1


def _resolve_line_span(orig_line: str, finding: ReviewFinding) -> tuple[int, int] | None:
    """apply_accepted_findings_to_document と同一規則で指摘の行内文字範囲を確定する（不整合は None）。"""
    start = finding.match_start
    end = finding.match_end
    if start is None or end is None:
        # 旧データ互換: 単一出現の場合のみ位置を解決
        if finding.original_excerpt and orig_line.count(finding.original_excerpt) == 1:
            pos = orig_line.find(finding.original_excerpt)
            start, end = pos, pos + len(finding.original_excerpt)
    if (
        start is None
        or end is None
        or start < 0
        or end > len(orig_line)
        or start > end
        or (finding.original_excerpt and orig_line[start:end] != finding.original_excerpt)
    ):
        return None
    return start, end


def _spans_overlap(first: tuple[int, int], second: tuple[int, int]) -> bool:
    if first == second:
        return True
    return first[0] < second[1] and second[0] < first[1]


@dataclass(frozen=True, slots=True)
class _PhysicalClaim:
    """未採用（却下・未対応）指摘が参照する原本要素上の物理範囲と、その論理位置（行・行内範囲）。"""

    target_start: int
    target_end: int
    line_no: int
    line_span: tuple[int, int]


def _render_counts(session: _OfficeSession) -> dict[tuple[int, int], int]:
    """原本要素の各文字が再構築テキスト上に何回出現するか（2 回以上は同一物理要素の別名出現）。"""
    counts: dict[tuple[int, int], int] = {}
    for line in session.lines:
        for _, src in line:
            if src is not None:
                counts[src] = counts.get(src, 0) + 1
    return counts


def _is_aliased_rendering(counts: dict[tuple[int, int], int], target: int, start: int, end: int) -> bool:
    offsets = range(start, end) if start < end else (start - 1, start)
    return any(counts.get((target, offset), 0) > 1 for offset in offsets)


def _run_patch(
    session: _OfficeSession,
    original_document: str,
    findings: list[ReviewFinding],
) -> tuple[list[str], list[str], list[str], list[str], int]:
    orig_lines = original_document.splitlines()
    rebuilt_lines = ["".join(ch for ch, _ in line) for line in session.lines]
    aligned = rebuilt_lines == orig_lines
    if not aligned:
        logger.warning(
            "Office 原本の再構築テキストが案件原文と一致しないため行単位パッチを適用しません（原文 %d 行 / 再構築 %d 行）",
            len(orig_lines),
            len(rebuilt_lines),
        )

    patched_ids: list[str] = []
    conflicted_ids: list[str] = []
    skipped_formula_ids: list[str] = []
    unmapped_ids: list[str] = []
    line_grouped: dict[int, list[ReviewFinding]] = {}
    doc_level: list[ReviewFinding] = []
    # 却下・未対応の指摘も物理要素へ写像し、採用指摘が同じ物理範囲を別の論理位置から書き換えないようにする
    unaccepted_claims: dict[int, list[_PhysicalClaim]] = {}

    for finding in findings:
        in_document = finding.line_number is not None and 1 <= finding.line_number <= len(orig_lines)
        if finding.decision != "accepted":
            if not (aligned and in_document):
                continue
            line_no = int(finding.line_number or 0)
            span = _resolve_line_span(orig_lines[line_no - 1], finding)
            resolved = _resolve_target_span(session.lines[line_no - 1], *span) if span is not None else None
            if span is not None and resolved is not None:
                target_index, t_start, t_end = resolved
                unaccepted_claims.setdefault(target_index, []).append(_PhysicalClaim(t_start, t_end, line_no, span))
            continue
        if in_document:
            line_grouped.setdefault(int(finding.line_number or 0), []).append(finding)
        else:
            doc_level.append(finding)

    render_counts = _render_counts(session) if aligned else {}
    edits_by_target: dict[int, list[_PlannedEdit]] = {}
    for line_no, group in sorted(line_grouped.items()):
        idx = line_no - 1
        orig_line = orig_lines[idx]
        spans: list[tuple[int, int, ReviewFinding]] = []
        for f in group:
            span = _resolve_line_span(orig_line, f)
            if span is None:
                conflicted_ids.append(f.finding_id)
                continue
            spans.append((span[0], span[1], f))

        spans.sort(key=lambda item: (item[0], item[1]), reverse=True)
        last_applied_start = len(orig_line) + 1
        for start, end, f in spans:
            if end > last_applied_start:
                conflicted_ids.append(f.finding_id)
                continue
            last_applied_start = start

            resolved = _resolve_target_span(session.lines[idx], start, end) if aligned else None
            if resolved is None:
                unmapped_ids.append(f.finding_id)
                continue
            target_index, t_start, t_end = resolved
            aliased_unaccepted = any(
                _spans_overlap((claim.target_start, claim.target_end), (t_start, t_end))
                and not (claim.line_no == line_no and _spans_overlap(claim.line_span, (start, end)))
                for claim in unaccepted_claims.get(target_index, [])
            )
            if aliased_unaccepted or _is_aliased_rendering(render_counts, target_index, t_start, t_end):
                # 同じ物理要素（結合セル等）が別の論理位置にも出現しているため、1 か所だけの修正として書き込めない
                conflicted_ids.append(f.finding_id)
                continue
            target = session.targets[target_index]
            status = target.classify(t_start, t_end)
            if status == "formula":
                skipped_formula_ids.append(f.finding_id)
                continue
            if status != "ok":
                unmapped_ids.append(f.finding_id)
                continue

            if f.delete_match:
                op_start, op_end, text = t_start, t_end, ""
            else:
                replacement = _effective_replacement(f)
                if replacement:
                    if not target.supports_multiline and _INLINE_BREAK_RE.search(_normalize_breaks(replacement)):
                        # Word/PowerPoint の run 内置換では改行を忠実に保持できないため黙って平坦化せず例外扱いとする
                        unmapped_ids.append(f.finding_id)
                        continue
                    op_start, op_end, text = t_start, t_end, target.prepare(replacement)
                else:
                    # 根拠確認マーカーは原文を残したまま直後へ挿入する（原文側の書式を保持）
                    marker = f"【要根拠確認 {f.finding_id}: {f.reviewer_comment or '審査確認待ち'}】"
                    op_start, op_end, text = t_end, t_end, target.prepare(marker)
            edits_by_target.setdefault(target_index, []).append(
                _PlannedEdit(f.finding_id, t_start, t_end, op_start, op_end, text)
            )

    # 同一要素への重なる編集は衝突扱いにし、右から左へ適用する
    for target_index, edits in edits_by_target.items():
        edits.sort(key=lambda edit: (edit.claim_start, edit.claim_end), reverse=True)
        last_claim_start: int | None = None
        target = session.targets[target_index]
        planned: list[_PlannedEdit] = []
        for edit in edits:
            if last_claim_start is not None and edit.claim_end > last_claim_start:
                conflicted_ids.append(edit.finding_id)
                continue
            planned.append(edit)
            last_claim_start = edit.claim_start

        limit = target.max_text_chars
        if limit is not None and planned:
            final_length = len(target.current_text()) + sum(
                target.display_length(edit.text) - (edit.op_end - edit.op_start) for edit in planned
            )
            if final_length > limit:
                # 上限超過のまま書き込むと Excel が修復・切り捨てを行うため、対象セルの指摘はすべて未反映とする
                logger.warning("Excel セルの修正後文字数 %d が上限 %d を超えるため書き込みません", final_length, limit)
                unmapped_ids.extend(edit.finding_id for edit in planned)
                continue

        for edit in planned:
            target.apply(edit.op_start, edit.op_end, edit.text)
            patched_ids.append(edit.finding_id)

    notes: list[tuple[str, str]] = []
    for finding in doc_level:
        note_text = _effective_replacement(finding) or finding.suggested_guidance
        notes.append((finding.finding_id, note_text))
        patched_ids.append(finding.finding_id)
    appended = session.append_notes(notes) if notes else 0

    return (
        sorted(patched_ids),
        sorted(conflicted_ids),
        sorted(skipped_formula_ids),
        sorted(unmapped_ids),
        appended,
    )


def _session_matches(session: _OfficeSession, original_document: str) -> bool:
    return ["".join(ch for ch, _ in line) for line in session.lines] == original_document.splitlines()


def patch_office_binary(
    raw_bytes: bytes,
    ext: str,
    original_document: str,
    findings: list[ReviewFinding],
) -> OfficePatchResult:
    """採用済み指摘だけを Office 原本へ書式保持のまま局所適用し、修正版バイナリを返す。

    ブロッキング処理のため、非同期コンテキストからは asyncio.to_thread で呼び出すこと。
    """
    normalized_ext = (ext or "").strip().lower()
    if normalized_ext and not normalized_ext.startswith("."):
        normalized_ext = f".{normalized_ext}"
    media_type = OFFICE_MEDIA_TYPES.get(normalized_ext)
    if media_type is None:
        allowed = ", ".join(sorted(OFFICE_MEDIA_TYPES))
        raise ValueError(f"書式保持パッチの対象外形式です（{normalized_ext or '拡張子なし'}）。対応形式: {allowed}")
    if not raw_bytes:
        raise ValueError("Office 原本が空です。")
    if len(raw_bytes) > MAX_PATCH_INPUT_BYTES:
        raise ValueError(f"Office 原本が上限（{MAX_PATCH_INPUT_BYTES // (1024 * 1024)}MB）を超えています。")
    _check_ooxml_zip_safety(raw_bytes)

    try:
        session = _open_session(normalized_ext, raw_bytes)
        if normalized_ext == ".docx" and not _session_matches(session, original_document):
            # 結合セルを重複出力していた旧抽出器で作成された案件は旧走査で対応付け、重複出現は別名参照として衝突判定する
            legacy_session = _DocxSession(raw_bytes, dedupe_merged_cells=False)
            if _session_matches(legacy_session, original_document):
                session = legacy_session
        patched, conflicted, skipped_formula, unmapped, appended = _run_patch(session, original_document, findings)
        patched_bytes = session.save()
    except ValueError:
        raise
    except Exception as exc:
        logger.warning("Office 原本への書式保持パッチに失敗しました（%s）: %s", normalized_ext, exc)
        raise ValueError(f"Office 原本への書式保持パッチに失敗しました（{normalized_ext}）: {exc}") from exc

    return OfficePatchResult(
        patched_bytes=patched_bytes,
        ext=normalized_ext,
        media_type=media_type,
        patched_finding_ids=patched,
        conflicted_finding_ids=conflicted,
        skipped_formula_finding_ids=skipped_formula,
        unmapped_finding_ids=unmapped,
        appended_notes=appended,
    )
