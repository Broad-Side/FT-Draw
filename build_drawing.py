#!/usr/bin/env python3
"""
Build a Draw.io wiring drawing from a project points.yml (schema_version 4).

How the drawing is laid out
---------------------------
Every point in points.yml becomes one "block", drawn in the order it appears
in the file. Each block is placed underneath the previous one.

Inside a block everything sits on rows that are `row_height` apart
(default 32):

    controller side   | terminal columns ...               | field device
    ------------------+------------------------------------+-------------
    row 0  UI1    [1] | ---- connection 1 (first wiring) ---| [SIG]
    row 1  C 1/2  [2] | ---- connection 2 ------------------| [+]
    row 2             | ---- connection 3 ------------------|

  * Controller rows come from the controller template YAML (one row per
    interface on that point, in the order the template lists them), so any
    BMS/BAS controller works as long as it has a template.
  * Field device rows come from field_device.interfaces, sorted by `order`.
  * Every entry under `wiring:` gets its own row, in the order written.

The block is as tall as whichever of those three lists is longest, and the
next point starts below it (never closer than layout.point_pitch_y).

Terminals are placed in columns using the terminal block `order`
(layout.terminal_block_info.terminal_blocks_order; X3-001 -> block X3 -> its
column). A terminal that is used by more than one connection is only drawn
once; later connections wire back to it.

After the points page, one extra page is added per terminal block that is
used (see render_strips), built from layout.terminal_block_info, then a
Breakers page if points.yml has breakers: (see render_breakers) and a
Relays page if it has relays: (see render_relays). A route end
{relay: R1, pin: A1} / {breaker: CB1, pin: 2} is drawn as the panel
terminal R1:A1 / CB1:2.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import re
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
import xml.etree.ElementTree as ET

import yaml

# --------------------------------------------------------------------------
# Drawing constants
# --------------------------------------------------------------------------
FONT = "fontFamily=Courier New;"
BOX = "rounded=0;whiteSpace=wrap;html=1;" + FONT

NAME_W, NAME_H = 207, 48          # equipment / tag / description text box
TYPE_W = 60                       # "UI1", "C 1/2" boxes
CONN_W = 20                       # controller terminal number box
TERM_W, TERM_H = 60, 12           # panel terminal box
FIELD_W = 30                      # field interface box ("SIG", "+")
LABEL_W, LABEL_H = 58, 14         # wire number label

EDGE_STYLE = (
    "edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;"
    "html=1;endArrow=none;strokeWidth=2;jumpStyle=arc;"
    "exitX=1;exitY=0.5;exitDx=0;exitDy=0;entryX=0;entryY=0.5;entryDx=0;entryDy=0;"
)


class ConfigError(Exception):
    """A problem in the YAML that the user needs to fix."""


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def safe_id(*parts) -> str:
    """Readable, stable Draw.io id, e.g. SNC01_UI1_signal."""
    return re.sub(r"[^A-Za-z0-9_]+", "_", "_".join(map(str, parts))).strip("_")


def hash_id(prefix: str, *parts) -> str:
    return f"{prefix}_{hashlib.sha1('|'.join(map(str, parts)).encode()).hexdigest()[:10]}"


def num(v: float) -> str:
    v = float(v)
    return str(int(v)) if v.is_integer() else str(v)


def short_name(interface: str) -> str:
    """Fallback box text when the controller template has no display_name:
    'output_common' -> 'OUT COM', 'supply' -> 'SUP'."""
    return " ".join(w[:3] for w in str(interface).upper().split("_") if w)


TERMINAL_RE = re.compile(r"^(?P<block>[A-Z0-9]+)-(?P<num>\d+)(?P<level>[A-Z]?)$")
LEVELS = {"single": "A", "fuse": "A", "double": "AB", "triple": "ABC"}
COLOURS = {  # terminal block colour -> (fill, font)
    "grey": ("#D9D9D9", "#000000"), "gray": ("#D9D9D9", "#000000"),
    "red": ("#E51400", "#FFFFFF"), "black": ("#000000", "#FFFFFF"),
    "blue": ("#1BA1E2", "#FFFFFF"), "white": ("#FFFFFF", "#000000"),
    "yellow": ("#FFE600", "#000000"), "green": ("#60A917", "#FFFFFF"),
    "orange": ("#FA6800", "#000000"), "brown": ("#A0522D", "#FFFFFF"),
}
COMMON_STROKE = "strokeWidth=3;"
# Wire colour name -> line colour on the drawing. White is drawn mid grey and
# green/yellow plain green, so both show up on a white page.
WIRE_COLOURS = {
    "red": "#E51400", "black": "#000000", "blue": "#0050EF", "dark-blue": "#001DBC",
    "light-blue": "#1BA1E2", "white": "#808080", "grey": "#A0A0A0", "gray": "#A0A0A0",
    "brown": "#A0522D", "orange": "#FA6800", "yellow": "#E3C800", "green": "#60A917",
    "green-yellow": "#60A917", "violet": "#6A00FF", "purple": "#6A00FF", "pink": "#F472D0",
}


def wire_draw_colour(colour: str, where: str) -> str:
    c = str(colour).strip().lower().replace("/", "-").replace(" ", "-")
    if c.startswith("#"):
        return c
    if c not in WIRE_COLOURS:
        raise ConfigError(f"{where}: unknown wire colour {colour!r} "
                          f"(use one of {', '.join(WIRE_COLOURS)}, or a #hex value)")
    return WIRE_COLOURS[c]


def terminal_block(terminal: str) -> str:
    """'X8-001B' -> 'X8'. A relay pin ('R1:A1') belongs to RELAYS, a breaker
    pin ('CB1:2') to BREAKERS. Anything else without a dash belongs to OTHER."""
    t = str(terminal)
    if is_pin(t):
        return PIN_BLOCKS.get(pin_kind(t), "OTHER")
    return t.split("-", 1)[0].upper() if "-" in t else "OTHER"


# A route end {relay: R1, pin: A1} or {breaker: CB1, pin: 2} is turned into
# the panel "terminal" R1:A1 / CB1:2 when points.yml is loaded, so it is
# ordered, drawn and coloured like any other panel terminal. Its column is
# the RELAYS / BREAKERS entry of terminal_blocks_order (default: OTHER).
RELAY_PIN_SEP = ":"
PIN_KINDS: dict[str, str] = {}     # component tag -> "relay" / "breaker" (set in main)
PIN_BLOCKS = {"relay": "RELAYS", "breaker": "BREAKERS"}


def relay_pin(tag, pin) -> str:
    return f"{tag}{RELAY_PIN_SEP}{pin}"


def is_pin(terminal) -> bool:
    """A relay or breaker pin (R1:A1, CB1:2), not a terminal block terminal."""
    return RELAY_PIN_SEP in str(terminal)


def pin_kind(terminal) -> str | None:
    return PIN_KINDS.get(split_relay_pin(terminal)[0]) if is_pin(terminal) else None


def is_relay_pin(terminal) -> bool:
    return pin_kind(terminal) == "relay"


def is_breaker_pin(terminal) -> bool:
    return pin_kind(terminal) == "breaker"


def split_relay_pin(terminal: str) -> tuple[str, str]:
    tag, pin = str(terminal).split(RELAY_PIN_SEP, 1)
    return tag, pin


# --------------------------------------------------------------------------
# Controller templates
# --------------------------------------------------------------------------
def find_controller_template(name: str, search_dirs: list[Path], kind: str = "controller") -> Path:
    """Find <name>.yml in the search dirs. Matches by file stem, case-insensitive,
    and also accepts a vendor prefix (JCI_SNC25152.yml matches SNC25152)."""
    wanted = str(name).lower()
    candidates = []
    for d in search_dirs:
        if d.is_dir():
            candidates += sorted(d.rglob("*.yml")) + sorted(d.rglob("*.yaml"))
    for p in candidates:
        if p.stem.lower() == wanted:
            return p
    for p in candidates:
        if p.stem.lower().endswith("_" + wanted) or wanted.endswith("_" + p.stem.lower()):
            return p
    raise ConfigError(
        f"{kind} template {name!r} not found in: " + ", ".join(str(d) for d in search_dirs)
    )


def load_controller_points(path: Path) -> dict:
    data = load_yaml(path)
    pts = data.get("points") or (data.get("controller") or {}).get("points")
    if not isinstance(pts, dict) or not pts:
        raise ConfigError(f"{path}: no 'points' found in controller template")
    return pts


# --------------------------------------------------------------------------
# Draw.io document
# --------------------------------------------------------------------------
@dataclass
class Box:
    id: str
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w


def _plain(label: str) -> str:
    """Visible text of a draw.io HTML label."""
    return html.unescape(re.sub(r"<[^>]+>", "", label or "")).replace("\xa0", " ").strip()


TEXT_SUFFIX = "_text"   # Client -> the box with id Client_text holds the value

# revHistory.csv column -> background cell id of that column in the history row
REV_HISTORY_IDS = {
    "Rev": "Rev_Number_History",
    "Date": "Rev_Date_History",
    "Description": "Rev_Description_History",
    "Reviewer": "Rev_Checked_History",
}


def fill_title_block(elements: list, fields: dict) -> list[str]:
    """Write each field into the background box with id <field>_text, e.g.
    projectDetails.yml "Client: MSFT" -> the box Client_text. The value
    replaces the box's placeholder text, so its font size and bold are kept.
    Returns the fields that had no such box."""
    by_id = {el.get("id"): el for el in elements}
    missing = []
    for key, value in fields.items():
        target = by_id.get(key + TEXT_SUFFIX)
        if target is None:
            missing.append(key)
        elif value is not None:
            set_text(target, value)
    return missing


def set_text(el, value) -> None:
    """Replace a cell's visible text, keeping its font tags (size, bold)."""
    attr = "label" if el.tag == "object" else "value"
    old = el.get(attr) or ""
    new = html.escape(str(value), quote=False)
    if _plain(old):
        parts = re.split(r"(<[^>]*>)", old)
        i = next(i for i, p in enumerate(parts) if not p.startswith("<") and p.strip())
        parts[i] = new
        el.set(attr, "".join(parts))
    else:
        el.set(attr, new)


def _geo(el):
    cell = el if el.tag == "mxCell" else el.find("mxCell")
    return cell.find("mxGeometry") if cell is not None else None


def fill_rev_history(elements: list, revisions: list) -> tuple[list, list[str]]:
    """Draw one revision history row per revision, newest at the top.

    The template row is the cells named in REV_HISTORY_IDS. The oldest
    revision goes in that row; each newer one is a copy drawn one row higher
    (row height = Rev_Number_History's height), so the list grows up the page.
    Returns the new element list and any REV_HISTORY_IDS cells not found."""
    by_id = {el.get("id"): el for el in elements}
    missing = [i for i in REV_HISTORY_IDS.values() if i not in by_id]
    row = {col: by_id[i] for col, i in REV_HISTORY_IDS.items() if i in by_id}
    if not row or not revisions:
        return elements, missing
    first = row.get("Rev", next(iter(row.values())))
    row_h = float(_geo(first).get("height", 18))
    at = min(elements.index(el) for el in row.values())
    out = [el for el in elements if not any(el is r for r in row.values())]
    new_cells = []
    for n, rev in enumerate(revisions):            # n = 0 oldest, bottom row
        for col, tpl in row.items():
            el = deepcopy(tpl)
            if n:
                el.set("id", f"{tpl.get('id')}_rev{n}")
            geo = _geo(el)
            geo.set("y", num(float(geo.get("y", 0)) - n * row_h))
            set_text(el, rev.get(col, ""))
            new_cells.append(el)
    return out[:at] + new_cells + out[at:], missing


def load_revisions(path: Path) -> list[dict]:
    """revHistory.csv rows (Rev, Date, Description, Drafter, Reviewer) in file
    order - add each new revision as the last line. Dates are shown as DD/MM/YY like the title block template;
    YYYY-MM-DD and YY-MM-DD are both accepted."""
    import csv
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()}
                for r in csv.DictReader(f)]
    rows = [r for r in rows if any(r.values())]
    for r in rows:
        m = re.fullmatch(r"(\d{2}|\d{4})-(\d{1,2})-(\d{1,2})", r.get("Date", ""))
        if m:
            r["Date"] = f"{int(m[3]):02d}/{int(m[2]):02d}/{m[1][-2:]}"
    return rows


class Drawing:
    def __init__(self, name: str, page_w: int = 1654, page_h: int = 1169,
                 title_fields: dict | None = None, revisions: list | None = None):
        self.mxfile = ET.Element("mxfile", {"host": "Electron"})
        # Title block values (projectDetails.yml), keyed by background cell id.
        self.title_fields = dict(title_fields or {})
        # revHistory.csv rows, oldest first.
        self.revisions = list(revisions or [])
        self.warned_background = False
        self.add_page(name, page_w, page_h)

    def add_page(self, name: str, page_w: int = 1654, page_h: int = 1169,
                 drawing_name: str | None = None):
        """Start a new page (tab) in the same file. Everything drawn after
        this goes onto the new page. drawing_name is what the title block's
        Drawing Name box shows; default is the page name."""
        self.page_name = drawing_name or name
        diagram = ET.SubElement(self.mxfile, "diagram", {"name": name, "id": safe_id("ft_draw", name)})
        self.model = model = ET.SubElement(diagram, "mxGraphModel", {
            "dx": "1200", "dy": "900", "grid": "1", "gridSize": "8", "guides": "1",
            "tooltips": "1", "connect": "1", "arrows": "1", "fold": "1", "page": "1",
            "pageScale": "1", "pageWidth": str(page_w), "pageHeight": str(page_h),
            "math": "0", "shadow": "0",
        })
        self.root = ET.SubElement(model, "root")
        ET.SubElement(self.root, "mxCell", {"id": "0"})
        ET.SubElement(self.root, "mxCell", {"id": "1", "parent": "0", "value": "Wiring"})
        self.ids: set[str] = set()

    def box(self, id_, value, x, y, w, h, style, **attrs) -> Box:
        if id_ in self.ids:
            raise ConfigError(f"internal: duplicate cell id {id_}")
        self.ids.add(id_)
        cell = ET.SubElement(self.root, "mxCell", {
            "id": id_, "parent": "1", "vertex": "1", "value": str(value), "style": style,
            **{k: str(v) for k, v in attrs.items()},
        })
        ET.SubElement(cell, "mxGeometry", {
            "x": num(x), "y": num(y), "width": num(w), "height": num(h), "as": "geometry",
        })
        return Box(id_, x, y, w, h)

    def wire(self, a: Box, b: Box, route_key: str, bend_x: float | None = None,
             entry_y: float = 0.5, exit_y: float = 0.5, extra_style: str = ""):
        """Wire a -> b. If bend_x is given and the two ends are on different
        rows, the vertical part of the wire is placed at x = bend_x.
        entry_y is where on b's left edge the wire lands (0 top, 1 bottom)."""
        id_ = hash_id("edge", route_key, a.id, b.id)
        self.ids.add(id_)
        style = (EDGE_STYLE.replace("entryY=0.5", f"entryY={entry_y:.4g}")
                 .replace("exitY=0.5", f"exitY={exit_y:.4g}")) + extra_style
        cell = ET.SubElement(self.root, "mxCell", {
            "id": id_, "parent": "1", "edge": "1", "source": a.id, "target": b.id,
            "value": "", "style": style,
        })
        geo = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        y1, y2 = a.y + a.h * exit_y, b.y + b.h * entry_y
        if bend_x is not None and y1 != y2:
            pts = ET.SubElement(geo, "Array", {"as": "points"})
            ET.SubElement(pts, "mxPoint", {"x": num(bend_x), "y": num(y1)})
            ET.SubElement(pts, "mxPoint", {"x": num(bend_x), "y": num(y2)})

    def add_background(self, path: Path):
        """Copy every cell from a background .drawio (title block, border...)
        onto a 'Background' layer that sits underneath the wiring."""
        src = ET.parse(path).getroot()
        diagram = src.find("diagram")
        model = diagram.find("mxGraphModel") if diagram is not None else None
        if model is None or model.find("root") is None:
            raise ConfigError(f"{path}: not an uncompressed draw.io file "
                              "(in draw.io: File > Properties > untick Compressed, then save)")
        src_root = model.find("root")
        for k in ("pageWidth", "pageHeight"):
            if model.get(k):
                self.model.set(k, model.get(k))

        # Background cells go before layer "1" (the wiring) so they draw underneath.
        # In draw.io the first layer in the file is the bottom one.
        bg_layer = "background_layer"
        self.ids.add(bg_layer)
        incoming = [deepcopy(el) for el in src_root if el.get("id") not in ("0", "1")]
        fields = {"Drawing_Name": self.page_name, **self.title_fields}
        if self.revisions:
            latest = self.revisions[-1]
            fields.setdefault("Rev_Number", latest["Rev"])
            fields.setdefault("Rev_Details", latest["Description"])
        missing = [f"{k}{TEXT_SUFFIX}" for k in fill_title_block(incoming, fields)]
        incoming, no_rev = fill_rev_history(incoming, self.revisions)
        if self.revisions:
            missing += no_rev
        if missing and not self.warned_background:     # once, not per page
            print(f"NOTE: {path.name} has no cell with id {', '.join(missing)} - "
                  "those values are not shown", file=sys.stderr)
        self.warned_background = True
        renamed = {}
        for el in incoming:
            old = el.get("id")
            new = old if old not in self.ids else "bg_" + old
            renamed[old] = new
            self.ids.add(new)

        insert_at = 1  # straight after the root cell "0"
        layer = ET.Element("mxCell", {"id": bg_layer, "value": "Background", "parent": "0"})
        self.root.insert(insert_at, layer)
        insert_at += 1
        for el in incoming:
            el.set("id", renamed[el.get("id")])
            cell = el if el.tag == "mxCell" else el.find("mxCell")
            if cell is not None:
                parent = cell.get("parent")
                if parent == "1":
                    cell.set("parent", bg_layer)
                elif parent in renamed:
                    cell.set("parent", renamed[parent])
                for attr in ("source", "target"):
                    if cell.get(attr) in renamed:
                        cell.set(attr, renamed[cell.get(attr)])
            # Extra layers in the background file (e.g. "Title Block") keep
            # their own layer and also end up underneath the wiring.
            self.root.insert(insert_at, el)
            insert_at += 1

    def edge(self, id_, style, source: str | None = None, target: str | None = None,
             points=(), source_point=None, target_point=None):
        """Plain edge. Ends are cell ids, or free (x, y) points when no cell."""
        self.ids.add(id_)
        attrs = {"id": id_, "parent": "1", "edge": "1", "value": "", "style": style}
        if source:
            attrs["source"] = source
        if target:
            attrs["target"] = target
        cell = ET.SubElement(self.root, "mxCell", attrs)
        geo = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        for pt, role in ((source_point, "sourcePoint"), (target_point, "targetPoint")):
            if pt is not None:
                ET.SubElement(geo, "mxPoint", {"x": num(pt[0]), "y": num(pt[1]), "as": role})
        if points:
            arr = ET.SubElement(geo, "Array", {"as": "points"})
            for x, y in points:
                ET.SubElement(arr, "mxPoint", {"x": num(x), "y": num(y)})

    def text(self, value, x, y, route_key: str, part=""):
        # The id names the wire (route + which wire), not its position or text,
        # so a label that only moves keeps its id and is not revision-clouded.
        self.box(hash_id("lbl", route_key, part), value, x, y, LABEL_W, LABEL_H,
                 "text;html=1;strokeColor=none;fillColor=none;align=center;"
                 "verticalAlign=middle;fontSize=10;" + FONT)

    def save(self, path: Path):
        # Wires go behind the boxes on every page: draw.io paints cells in
        # file order, so a wire written after a box would sit on top of it
        # where it meets or touches the box.
        for root in self.mxfile.iter("root"):
            cells = list(root)
            wires = [c for c in cells if c.get("edge") == "1" and c.get("parent") == "1"]
            if not wires:
                continue
            for c in wires:
                root.remove(c)
            at = next(i for i, c in enumerate(list(root)) if c.get("id") == "1") + 1
            for k, c in enumerate(wires):
                root.insert(at + k, c)
        ET.indent(self.mxfile, space="  ")
        ET.ElementTree(self.mxfile).write(path, encoding="utf-8", xml_declaration=True)


# --------------------------------------------------------------------------
# Layout settings
# --------------------------------------------------------------------------
@dataclass
class Layout:
    origin_x: float
    origin_y: float
    row_h: float
    pitch: float
    gap: float
    term_x0: float
    term_step: float
    field_x: float
    field_label_w: float
    field_jog: float
    block_order: dict = field(default_factory=dict)
    block_info: dict = field(default_factory=dict)
    strip_area: tuple = (16, 1386)
    circuits: dict = field(default_factory=dict)       # name -> line colour
    role_circuits: dict = field(default_factory=dict)  # controller interface role -> circuit
    default_circuit: str | None = None
    relays: dict = field(default_factory=dict)         # tag -> loaded relay (load_relays)
    breakers: dict = field(default_factory=dict)       # tag -> loaded breaker (load_breakers)

    @classmethod
    def from_yaml(cls, cfg: dict) -> "Layout":
        o = cfg.get("controller_origin") or {}
        info_cfg = dict(cfg.get("terminal_block_info") or {})
        # Column order can be written in any of these places (later wins):
        #   layout.terminal_blocks                       (older files)
        #   layout.terminal_blocks_order
        #   layout.terminal_block_info.terminal_blocks_order
        #   layout.terminal_block_info.<block>.order
        order_sources = [cfg.get("terminal_blocks"), cfg.get("terminal_blocks_order"),
                         info_cfg.pop("terminal_blocks_order", None),
                         {k: v["order"] for k, v in info_cfg.items()
                          if isinstance(v, dict) and "order" in v}]
        blocks = {}
        for src in order_sources:
            for k, v in (src or {}).items():
                blocks[str(k).upper()] = int(v.get("order") if isinstance(v, dict) else v)
        info = {str(k).upper(): (v or {}) for k, v in info_cfg.items()}
        return cls(
            origin_x=float(o.get("x", 40)),
            origin_y=float(o.get("y", 80)),
            row_h=float(cfg.get("row_height", 32)),
            pitch=float(cfg.get("point_pitch_y", 96)),
            gap=float(cfg.get("point_vertical_gap", 8)),
            term_x0=float(cfg.get("terminal_origin_x", 435)),
            term_step=float(cfg.get("terminal_column_spacing", 210)),
            field_x=float(cfg.get("field_device_x", 1228)),
            field_label_w=float(cfg.get("field_device_width", 150)) - FIELD_W,
            # Wires that change row before a field device drop vertically
            # this far left of the device, i.e. tight to the right.
            field_jog=float(cfg.get("field_device_jog_offset", 12)),
            block_order=blocks,
            block_info=info,
            strip_area=(float((cfg.get("terminal_strip_area") or {}).get("left", 16)),
                        float((cfg.get("terminal_strip_area") or {}).get("right", 1386))),
            **load_circuits(cfg, info),
        )

    def order(self, terminal: str) -> int:
        default = self.block_order.get("OTHER", max(self.block_order.values(), default=0) + 1)
        return self.block_order.get(terminal_block(terminal), default)

    def terminal_x(self, terminal: str) -> float:
        return self.term_x0 + (self.order(terminal) - 1) * self.term_step

    def is_common(self, terminal: str) -> bool:
        """True if the terminal (X8-002A) or its whole number (X8-002) is
        listed in that block's commons."""
        m = TERMINAL_RE.match(str(terminal).upper())
        if not m:
            return False
        commons = {str(c).upper() for c in (self.block_info.get(m["block"], {}).get("commons") or [])}
        return f"{m['block']}-{m['num']}{m['level']}" in commons or f"{m['block']}-{m['num']}" in commons

    def is_earth(self, terminal: str) -> bool:
        """True if the terminal's block has earth: true (e.g. X0)."""
        return bool(self.block_info.get(terminal_block(terminal), {}).get("earth"))

    def earth_stroke(self, terminal: str) -> str:
        colour = str(self.block_info.get(terminal_block(terminal), {}).get("color", "")).lower()
        return COLOURS.get(colour, (colour,))[0] if colour else "#60A917"


# --------------------------------------------------------------------------
# Panel wire circuits and colours
# --------------------------------------------------------------------------
# layout.wire_circuits names each circuit and its wire colour, with an
# optional second (stripe) colour for two-colour wires such as blue/white. A route takes
# its circuit from (first that applies):
#   1. its own circuit: key,
#   2. the circuit: of any terminal block it touches (X3 -> 24VDC ...),
#   3. the controller interface's role (layout.role_circuits),
#   4. layout.default_circuit (SIGNAL if that circuit exists).
# A field wire in a cable is drawn in its core's colour instead.
DEFAULT_ROLE_CIRCUITS = {"signal_common": "0VDC"}
CIRCUIT_KEYS = {"colour", "draw", "stripe", "stripe_draw"}


def colour_style(c, where: str) -> str:
    """Edge style for a wire colour: a name or #hex, or a map
    {colour, draw, stripe, stripe_draw} for a two-colour (striped) wire."""
    c = c if isinstance(c, dict) else {"colour": c}
    unknown = set(c) - CIRCUIT_KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(map(str, unknown)))} "
                          f"(allowed: {', '.join(sorted(CIRCUIT_KEYS))})")
    if not c.get("colour") and not c.get("draw"):
        raise ConfigError(f"{where}: needs a colour")
    main = wire_draw_colour(c.get("draw") or c["colour"], where)
    if c.get("stripe") or c.get("stripe_draw"):
        # Two-colour wire: draw.io's wire shape draws fillColor in the dashes
        # and strokeColor in the gaps, so dashPattern "8 2" gives 8 of the
        # main colour to every 2 of the stripe (orange/white reads as orange).
        stripe = wire_draw_colour(c.get("stripe_draw") or c["stripe"], f"{where}.stripe")
        return f"shape=wire;dashed=1;dashPattern=8 2;fillColor={main};strokeColor={stripe};"
    return f"strokeColor={main};"


def load_circuits(cfg: dict, block_info: dict) -> dict:
    raw = cfg.get("wire_circuits") or {}
    if not isinstance(raw, dict):
        raise ConfigError("layout.wire_circuits must map circuit name -> {colour, draw}")
    circuits = {}   # name -> edge style for that circuit's wires
    for name, c in raw.items():
        circuits[str(name)] = colour_style(c, f"layout.wire_circuits.{name}")
    if not circuits:
        return {}
    roles = {**DEFAULT_ROLE_CIRCUITS, **{str(k): str(v) for k, v in (cfg.get("role_circuits") or {}).items()}}
    roles = {k: v for k, v in roles.items() if v in circuits or k in (cfg.get("role_circuits") or {})}
    default = cfg.get("default_circuit") or ("SIGNAL" if "SIGNAL" in circuits else None)
    for where, name in ([(f"layout.role_circuits.{k}", v) for k, v in roles.items()]
                        + [(f"layout.terminal_block_info.{b}.circuit", i.get("circuit"))
                           for b, i in block_info.items() if isinstance(i, dict) and i.get("circuit")]
                        + ([("layout.default_circuit", default)] if default else [])):
        if str(name) not in circuits:
            raise ConfigError(f"{where}: circuit {name!r} is not in layout.wire_circuits "
                              f"(have: {', '.join(circuits)})")
    return {"circuits": circuits, "role_circuits": roles,
            "default_circuit": str(default) if default else None}


def route_circuit(r: dict, layout: "Layout", ctrl_points: dict, ctrl: str, where: str) -> str | None:
    """The circuit a route belongs to, or None if no circuits are set up."""
    if not layout.circuits:
        return None
    if r.get("circuit") is not None:
        if str(r["circuit"]) not in layout.circuits:
            raise ConfigError(f"{where}: circuit {r['circuit']!r} is not in layout.wire_circuits "
                              f"(have: {', '.join(layout.circuits)})")
        return str(r["circuit"])
    found = {}
    for t in route_terminals(r):
        c = layout.block_info.get(terminal_block(t), {}).get("circuit")
        if c:
            found.setdefault(str(c), t)
    if len(found) > 1:
        raise ConfigError(f"{where}: connects different circuits: "
                          + ", ".join(f"{t} ({c})" for c, t in found.items())
                          + " - check the wiring, or set circuit: on the route if it is right")
    if found:
        return next(iter(found))
    for t in route_terminals(r):
        c = relay_pin_circuit(layout, t)
        if c:
            return c
    src = r["from"]
    if "point" in src:
        role = ctrl_points[ctrl][src["point"]]["interfaces"][src["interface"]].get("role")
        if role in layout.role_circuits:
            return layout.role_circuits[role]
    return layout.default_circuit


def relay_pin_circuit(layout: "Layout", terminal: str) -> str | None:
    """The circuit a relay coil pin should be on: A1 (first coil pin) ->
    coil_circuit, A2 -> coil_return_circuit. A breaker pin -> the breaker's
    circuit. None for relay contacts and other terminals."""
    if is_breaker_pin(terminal):
        return layout.breakers[split_relay_pin(terminal)[0]]["circuit"]
    if not is_relay_pin(terminal):
        return None
    tag, pin = split_relay_pin(terminal)
    rl = layout.relays.get(tag)
    if not rl or pin not in rl["coil"]:
        return None
    return rl["coil_circuit"] if pin == rl["coil"][0] else rl["coil_return_circuit"]


def core_colour(core: str) -> str:
    """'1-white' -> 'white' (pair number dropped)."""
    return re.sub(r"^\d+-", "", str(core))


def segment_strokes(r: dict, layout: "Layout", ctrl_points: dict, ctrl: str, where: str) -> list[str]:
    """Extra edge style for each wire of a route: its line colour, dashed for screens."""
    circuit = route_circuit(r, layout, ctrl_points, ctrl, where)
    base = layout.circuits.get(circuit, "") if circuit else ""
    cable = r.get("cable") or {}
    screen = cable.get("core") == "screen"
    if screen and not base and "terminal" in r["from"]:
        base = f"strokeColor={layout.earth_stroke(r['from']['terminal'])};"
    if screen and "dashed=1;" not in base:
        base += "dashed=1;"
    out = []
    n = len(r["labels"])
    for i in range(n):
        style = base
        if i == n - 1 and cable and not screen and "terminal" not in r["to"]:
            style = cable.get("_style") or \
                f"strokeColor={wire_draw_colour(core_colour(cable['core']), f'{where}: cable core')};"
        out.append(style)
    return out


def wire_number_problems(points: dict, ctrl_points: dict) -> list[str]:
    """Wire numbers that don't follow the rule:
         wire landing on a terminal  -> that terminal without the X  (8-001B)
         link between two blocks     -> <from><to>-<nnn>              (38-001)
    Warnings only; labels stay as written."""
    def number(t: str) -> str | None:
        m = TERMINAL_RE.match(str(t).upper())
        return f"{re.sub(r'^[A-Z]+', '', m['block'])}-{m['num']}{m['level']}" if m else None

    out = []
    for tag, p in points.items():
        for rname, r in (p.get("wiring") or {}).items():
            src, dst = r["from"], r["to"]
            ends = [src.get("terminal")] + list(r["via"]) + [dst.get("terminal")]
            for i, lbl in enumerate(r["labels"]):
                if lbl in (None, ""):
                    continue
                a, b = ends[i], ends[i + 1]
                ok = [n for n in (number(a) if a else None, number(b) if b else None) if n]
                link = None
                if a and b and not is_pin(a) and not is_pin(b) \
                        and terminal_block(a) != terminal_block(b):
                    da, db = (re.sub(r"^[A-Z]+", "", terminal_block(t)) for t in (a, b))
                    link = f"{da}{db}-"
                    if re.fullmatch(rf"{re.escape(link)}\d{{3}}", str(lbl)):
                        continue
                if not ok or str(lbl) in ok:
                    continue
                want = " or ".join(ok + ([f"{link}nnn"] if link else []))
                out.append(f"{tag}.wiring.{rname}: wire number {lbl!r} doesn't follow the "
                           f"numbering rule (expected {want})")
    return out


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
def route_terminals(route: dict) -> list[str]:
    """All panel terminals on a route, controller side -> field side."""
    src, dst = route["from"], route["to"]
    out = [src["terminal"]] if "terminal" in src else []
    out += list(route["via"])
    out += [dst["terminal"]] if "terminal" in dst else []
    return out


def normalise_direction(points: dict, layout: Layout) -> None:
    """A wire between two panel terminals has no fixed direction, so if one
    is written field-side first (e.g. from X8-002B to X4-001) flip it so it
    runs controller -> field like everything else. via and labels flip too."""
    for tag, p in points.items():
        for rname, r in (p.get("wiring") or {}).items():
            src, dst = r.get("from") or {}, r.get("to") or {}
            if set(src) != {"terminal"} or set(dst) != {"terminal"}:
                continue
            if not isinstance(r.get("via"), list) or not isinstance(r.get("labels"), list):
                continue
            terms = route_terminals(r)
            orders = [layout.order(t) for t in terms]
            if orders != sorted(orders) and orders[::-1] == sorted(orders):
                r["from"], r["to"] = {"terminal": dst["terminal"]}, {"terminal": src["terminal"]}
                r["via"] = list(reversed(r["via"]))
                r["labels"] = list(reversed(r["labels"]))
                print(f"NOTE: {tag}.wiring.{rname} drawn as {dst['terminal']} -> {src['terminal']} "
                      "(written the other way round in points.yml)", file=sys.stderr)


# --------------------------------------------------------------------------
# Cables
# --------------------------------------------------------------------------
# cableTypes/*.yml holds the cable specs (cable_types: <key>: {...}); the
# project's cables.yml gives each physical cable a tag and a type; a wiring
# route names one of those cables and the core it uses on its field wire.
def load_cable_types(dirs: list[Path]) -> dict:
    types: dict = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.yml")) + sorted(d.rglob("*.yaml")):
            section = load_yaml(path).get("cable_types") or {}
            if not isinstance(section, dict):
                raise ConfigError(f"{path}: cable_types must be a mapping of type key -> details")
            for key, spec in section.items():
                if str(key) in types:
                    raise ConfigError(f"{path}: cable type {key!r} is already defined in another file")
                if not isinstance(spec, dict):
                    raise ConfigError(f"{path}: cable type {key!r} must be a mapping")
                where = f"{path}: cable type {key!r}"
                types[str(key)] = {**spec, "_cores": cable_cores(spec, where),
                                   "_styles": cable_core_styles(spec, where)}
    return types


def cable_cores(spec: dict, where: str) -> list[str]:
    """Core names a wire can use: pairs + pair_colours -> 1-white, 1-black,
    2-white...; or cores: [...] as written; plus "screen" if screen: true."""
    if "pairs" in spec and "cores" in spec:
        raise ConfigError(f"{where}: use pairs or cores, not both")
    if "pairs" in spec:
        n, colours = spec["pairs"], spec.get("pair_colours")
        if not isinstance(n, int) or n < 1:
            raise ConfigError(f"{where}: pairs must be a whole number >= 1")
        if not isinstance(colours, list) or len(colours) != 2:
            raise ConfigError(f"{where}: pair_colours must list the two colours of a pair")
        cores = [f"{i}-{c}" for i in range(1, n + 1) for c in colours]
    elif isinstance(spec.get("cores"), list) and spec["cores"]:
        cores = [core_name(c) for c in spec["cores"]]
    else:
        raise ConfigError(f"{where}: needs pairs + pair_colours, or a cores list")
    return cores + (["screen"] if spec.get("screen") else [])


def core_name(c) -> str:
    """A core as written in cores: 'red' -> 'red'; {colour: blue, stripe: white} -> 'blue/white'."""
    if isinstance(c, dict):
        return str(c.get("colour") or c.get("draw")) + (f"/{c['stripe']}" if c.get("stripe") else "")
    return str(c)


def cable_core_styles(spec: dict, where: str) -> dict:
    """Core name -> edge style, for cores written as {colour, draw, stripe, stripe_draw}."""
    out = {}
    for c in spec.get("cores") or []:
        if isinstance(c, dict):
            out[core_name(c)] = colour_style(c, f"{where}: core {core_name(c)}")
    return out


def load_cables(path: Path, cable_types: dict) -> dict:
    cables = load_yaml(path).get("cables") or {}
    if not isinstance(cables, dict):
        raise ConfigError(f"{path}: cables must be a mapping of tag -> details")
    for tag, c in cables.items():
        ctype = (c or {}).get("type")
        if str(ctype) not in cable_types:
            raise ConfigError(f"{path}: cable {tag}: type {ctype!r} is not in the cable type library "
                              f"(have: {', '.join(cable_types) or 'none'})")
    return {str(k): v for k, v in cables.items()}


def cable_text(cable: dict) -> str:
    return f"{cable['tag']} / {cable['core']}"


# --------------------------------------------------------------------------
# Relays
# --------------------------------------------------------------------------
# points.yml relays: <tag>: {type, description, coil_circuit, ...}. The type
# is a file in relayTemplates/ (SPDT.yml, DPDT.yml) that lists the coil pins,
# the contact pins of each pole and the library shape. Wiring routes start or
# end on a pin with {relay: R1, pin: A1}.
RELAY_KEYS = {"type", "description", "coil_circuit", "coil_return_circuit", "model"}


def load_relays(project: dict, search: list[Path], shape_dirs: list[Path],
                layout: Layout, taken: set) -> dict:
    raw = project.get("relays") or {}
    if (project.get("layout") or {}).get("relays") is not None:
        raise ConfigError("layout.relays: relays are panel components, not layout settings - "
                          "move the relays: section to the top level of points.yml (next to devices:)")
    if not isinstance(raw, dict):
        raise ConfigError("relays: must be a map of relay tag -> settings")
    relays = {}
    for tag, cfg in raw.items():
        tag, where = str(tag), f"relays.{tag}"
        if not isinstance(cfg, dict):
            raise ConfigError(f"{where}: must be a map, e.g. {{type: DPDT, coil_circuit: 24VAC}}")
        if tag in taken:
            raise ConfigError(f"{where}: {tag} is already a controller or device tag")
        if RELAY_PIN_SEP in tag:
            raise ConfigError(f"{where}: a relay tag can't contain '{RELAY_PIN_SEP}'")
        unknown = set(map(str, cfg)) - RELAY_KEYS
        if unknown:
            raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))} "
                              f"(allowed: {', '.join(sorted(RELAY_KEYS))}; the number of "
                              "contacts and the pin numbers come from the relay type)")
        if not cfg.get("type"):
            raise ConfigError(f"{where}: needs type: (a file in relayTemplates/, e.g. DPDT)")
        path = find_controller_template(cfg["type"], search, kind="relay")
        tpl = load_yaml(path)
        coil = [str(p) for p in (tpl.get("coil") or [])]
        poles = tpl.get("poles") or {}
        if len(coil) != 2 or not isinstance(poles, dict) or not poles:
            raise ConfigError(f"{path}: a relay template needs coil: [A1, A2] and poles:")
        contacts = {}
        for n, pole in poles.items():
            if isinstance(pole, dict):     # YAML reads an unquoted no: as False
                pole = {("no" if k is False else str(k)): v for k, v in pole.items()}
            if not isinstance(pole, dict) or set(pole) - {"com", "nc", "no"} or "com" not in pole:
                raise ConfigError(f"{path}: poles.{n} must be {{com: .., nc: .., no: ..}}")
            for role, pin in pole.items():
                contacts[str(pin)] = (n, role)
        pins = coil + list(contacts)
        if len(set(pins)) != len(pins):
            raise ConfigError(f"{path}: a pin number is used twice")

        circuits = layout.circuits
        coil_c = cfg.get("coil_circuit")
        if coil_c is not None and circuits and str(coil_c) not in circuits:
            raise ConfigError(f"{where}.coil_circuit: {coil_c!r} is not in layout.wire_circuits "
                              f"(have: {', '.join(circuits)})")
        ret_c = cfg.get("coil_return_circuit")
        if ret_c is None and coil_c is not None:
            # 24VAC -> 24VAC_COM when that circuit exists, else the same circuit
            ret_c = f"{coil_c}_COM" if f"{coil_c}_COM" in circuits else coil_c
        if ret_c is not None and circuits and str(ret_c) not in circuits:
            raise ConfigError(f"{where}.coil_return_circuit: {ret_c!r} is not in layout.wire_circuits "
                              f"(have: {', '.join(circuits)})")

        shape_name = str((tpl.get("drawing") or {}).get("shape") or "")
        shape_path = next((d / f"{shape_name}.drawio" for d in shape_dirs
                           if shape_name and (d / f"{shape_name}.drawio").is_file()), None)
        shape = load_rs_shape(shape_path) if shape_path else None
        if shape_name and shape is None:
            print(f"NOTE: {where}: shape {shape_name!r} not found, drawn as a plain box on the Relays page",
                  file=sys.stderr)
        if shape is not None:
            missing = [p for p in pins if p not in shape.points]
            if missing:
                raise ConfigError(f"{shape_path}: no pin dot with point= {', '.join(missing)} "
                                  f"(needed by {path.name})")
        relays[tag] = {
            "tag": tag, "type": str(cfg["type"]), "template": path,
            "description": str(cfg.get("description") or ""),
            "model": str(cfg.get("model") or ""),
            "coil": coil, "contacts": contacts, "pins": pins,
            "coil_circuit": None if coil_c is None else str(coil_c),
            "coil_return_circuit": None if ret_c is None else str(ret_c),
            "shape": shape,
        }
    return relays


def resolve_relay_ends(points: dict, relays: dict, breakers: dict | None = None) -> None:
    """from/to {relay: R1, pin: A1} -> {terminal: R1:A1}, and the same for
    {breaker: CB1, pin: 2} -> {terminal: CB1:2}."""
    kinds = {"relay": (relays, "relays"), "breaker": (breakers or {}, "breakers")}
    for tag, p in points.items():
        for rname, r in (p.get("wiring") or {}).items():
            where = f"{tag}.wiring.{rname}"
            if not isinstance(r, dict):
                continue
            for end in ("from", "to"):
                e = r.get(end)
                kind = next((k for k in kinds if isinstance(e, dict) and k in e), None)
                if kind is None:
                    continue
                parts, section = kinds[kind]
                if set(e) != {kind, "pin"}:
                    raise ConfigError(f"{where}: {end} must be {{{kind}: <tag>, pin: <pin>}}")
                ctag, pin = str(e[kind]), str(e["pin"])
                if ctag not in parts:
                    raise ConfigError(f"{where}: {kind} {ctag!r} is not under {section}: "
                                      f"(have: {', '.join(parts) or 'none'})")
                if pin not in parts[ctag]["pins"]:
                    raise ConfigError(f"{where}: {kind} {ctag} ({parts[ctag]['type']}) has no pin {pin!r} "
                                      f"(has: {', '.join(parts[ctag]['pins'])})")
                r[end] = {"terminal": relay_pin(ctag, pin)}
            for t in r.get("via") or []:
                if is_pin(t):
                    raise ConfigError(f"{where}: via can't go through a relay or breaker pin ({t}); "
                                      "end the route on the pin with to: {relay/breaker: .., pin: ..} "
                                      "and start a new route from the next pin")


# --------------------------------------------------------------------------
# Circuit breakers
# --------------------------------------------------------------------------
# points.yml breakers: <tag>: {voltage, poles, rating, ..., connections}.
# Pins are IEC numbered: pole n has line pin 2n-1 and load pin 2n (1P: 1/2,
# 2P: 1/2 + 3/4). connections: lists the wires on each pin; they are drawn on
# the Breakers page and on the terminal strip page of the terminal at the
# other end. Point wiring can also start or end on a pin with {breaker, pin}.
BREAKER_KEYS = {"voltage", "poles", "rating", "curve", "description", "model", "circuit",
                "connections"}
DEFAULT_BREAKER_GROUPS = ["240VAC", "24VAC", "24VDC", "12VDC"]


def breaker_voltage(v) -> str:
    """'24 vac' -> '24VAC'."""
    return re.sub(r"\s+", "", str(v)).upper()


def load_breakers(project: dict, layout: Layout, taken: set) -> dict:
    raw = project.get("breakers") or {}
    if (project.get("layout") or {}).get("breakers") is not None:
        raise ConfigError("layout.breakers: move the breakers: section to the top level of points.yml")
    if not isinstance(raw, dict):
        raise ConfigError("breakers: must be a map of breaker tag -> settings")
    out = {}
    for tag, cfg in raw.items():
        tag, where = str(tag), f"breakers.{tag}"
        if not isinstance(cfg, dict):
            raise ConfigError(f"{where}: must be a map, e.g. {{voltage: 24VAC, poles: 1, rating: 6A}}")
        if tag in taken:
            raise ConfigError(f"{where}: {tag} is already a controller, device or relay tag")
        if RELAY_PIN_SEP in tag:
            raise ConfigError(f"{where}: a breaker tag can't contain '{RELAY_PIN_SEP}'")
        unknown = set(map(str, cfg)) - BREAKER_KEYS
        if unknown:
            raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))} "
                              f"(allowed: {', '.join(sorted(BREAKER_KEYS))})")
        if not cfg.get("voltage"):
            raise ConfigError(f"{where}: needs voltage: (e.g. 240VAC, 24VAC, 24VDC, 12VDC) - "
                              "it decides the group on the Breakers page")
        volts = breaker_voltage(cfg["voltage"])
        poles = cfg.get("poles", 1)
        if not isinstance(poles, int) or not 1 <= poles <= 4:
            raise ConfigError(f"{where}.poles: must be 1, 2, 3 or 4")
        pins = [str(i) for i in range(1, 2 * poles + 1)]
        circuit = cfg.get("circuit")
        if circuit is None and volts in layout.circuits:
            circuit = volts
        if circuit is not None and layout.circuits and str(circuit) not in layout.circuits:
            raise ConfigError(f"{where}.circuit: {circuit!r} is not in layout.wire_circuits "
                              f"(have: {', '.join(layout.circuits)})")
        conns = {}
        for pin, lst in (cfg.get("connections") or {}).items():
            pin = str(pin)
            if pin not in pins:
                raise ConfigError(f"{where}.connections: a {poles}-pole breaker has no pin {pin!r} "
                                  f"(has: {', '.join(pins)}; odd = line side, even = load side)")
            lst = lst if isinstance(lst, list) else [lst]
            items = []
            for c in lst:
                c = {"to": c} if isinstance(c, (str, int)) else c
                if not isinstance(c, dict) or not c.get("to") or set(c) - {"to", "label"}:
                    raise ConfigError(f"{where}.connections.{pin}: each wire is {{to: X5-001, label: 5-001}} "
                                      "(to: a terminal, another pin like CB1:2, or any text)")
                items.append({"to": str(c["to"]),
                              "label": "" if c.get("label") is None else str(c["label"])})
            conns[pin] = items
        out[tag] = {"tag": tag, "type": f"{poles}P", "voltage": volts, "poles": poles, "pins": pins,
                    "rating": str(cfg.get("rating") or ""), "curve": str(cfg.get("curve") or ""),
                    "description": str(cfg.get("description") or ""),
                    "model": str(cfg.get("model") or ""),
                    "circuit": None if circuit is None else str(circuit), "connections": conns}
    return out


def breaker_segments(layout: Layout) -> list[tuple]:
    """The wires under each breaker's connections:, in the same form as
    wire_segments. A breaker pin end is ("terminal", "CB1:2") so it shows as a
    terminal box on the strip page of the terminal at the other end."""
    out = []
    parts = {**layout.relays, **layout.breakers}
    for tag, b in layout.breakers.items():
        for pin, conns in b["connections"].items():
            me = ("terminal", relay_pin(tag, pin))
            for c in conns:
                to, where = c["to"], f"breakers.{tag}.connections.{pin}"
                if is_pin(to):
                    otag, opin = split_relay_pin(to)
                    if otag not in parts or opin not in parts[otag]["pins"]:
                        raise ConfigError(f"{where}: {to} is not a relay or breaker pin")
                    other = ("relay", to) if is_relay_pin(to) else ("terminal", to)
                elif TERMINAL_RE.match(to.upper()):
                    other = ("terminal", to)
                else:
                    other = ("text", to)
                circuit = b["circuit"]
                if other[0] == "terminal":
                    bc = layout.block_info.get(terminal_block(to), {}).get("circuit")
                    if bc and circuit and str(bc) != circuit:
                        print(f"WARNING: {where}: {to} is on the {bc} circuit but {tag} is {circuit}",
                              file=sys.stderr)
                    circuit = str(bc) if bc else circuit
                out.append((me, other, c["label"], layout.circuits.get(circuit, "") if circuit else ""))
    return out


def validate(points: dict, controllers: dict, ctrl_points: dict, layout: Layout,
             ignore_order: bool, cables: dict | None = None,
             cable_types: dict | None = None, used_elsewhere: set | None = None) -> None:
    """used_elsewhere: cable tags used by something other than point wiring
    (e.g. an RS485 network's cable:), so they are not reported as unused."""
    cables, cable_types = cables or {}, cable_types or {}
    used = {}
    cores_used: dict[tuple, str] = {}
    for tag, p in points.items():
        ctrl = p.get("controller")
        cp = (p.get("controller_point") or {}).get("point")
        if ctrl not in controllers:
            raise ConfigError(f"{tag}: unknown controller {ctrl!r} (add it under controllers:)")
        if not cp:
            raise ConfigError(f"{tag}: controller_point.point is required")
        if cp not in ctrl_points[ctrl]:
            raise ConfigError(f"{tag}: point {cp!r} does not exist on {ctrl}'s controller template")
        if (ctrl, cp) in used:
            raise ConfigError(f"{tag}: {ctrl}.{cp} is already used by {used[(ctrl, cp)]}")
        used[(ctrl, cp)] = tag

        fifs = (p.get("field_device") or {}).get("interfaces") or {}
        to_field = any(isinstance(r, dict) and "field_interface" in (r.get("to") or {})
                       for r in (p.get("wiring") or {}).values())
        if not fifs and to_field:
            raise ConfigError(f"{tag}: field_device.interfaces is required "
                              "(a route goes to: {field_interface: ..})")
        orders = [v.get("order") for v in fifs.values()]
        if any(not isinstance(o, int) or o < 1 for o in orders) or len(set(orders)) != len(orders):
            raise ConfigError(f"{tag}: field_device.interfaces orders must be unique whole numbers >= 1")

        cifs = ctrl_points[ctrl][cp].get("interfaces") or {}
        for rname, r in (p.get("wiring") or {}).items():
            where = f"{tag}.wiring.{rname}"
            missing = [k for k in ("from", "via", "labels", "to") if k not in r]
            if missing:
                raise ConfigError(f"{where}: missing {', '.join(missing)}")
            if not isinstance(r["via"], list) or not isinstance(r["labels"], list):
                raise ConfigError(f"{where}: via and labels must be lists")
            if len(r["labels"]) != len(r["via"]) + 1:
                raise ConfigError(
                    f"{where}: needs {len(r['via']) + 1} labels (one per wire), has {len(r['labels'])}"
                )
            src, dst = r["from"], r["to"]
            if set(src) not in ({"point", "interface"}, {"terminal"}):
                raise ConfigError(f"{where}: from must be {{point, interface}} or {{terminal}}")
            if set(dst) not in ({"field_interface"}, {"terminal"}, {"cut_back"}):
                raise ConfigError(f"{where}: to must be {{field_interface}}, {{terminal}} or {{cut_back: true}}")
            if "cut_back" in dst and dst["cut_back"] is not True:
                raise ConfigError(f"{where}: cut_back must be true")
            if "point" in src:
                spoint = src["point"]
                if spoint not in ctrl_points[ctrl]:
                    raise ConfigError(f"{where}: from.point {spoint!r} not on {ctrl}'s controller template")
                sifs = ctrl_points[ctrl][spoint].get("interfaces") or {}
                if src["interface"] not in sifs:
                    raise ConfigError(
                        f"{where}: {spoint} has no interface {src['interface']!r} "
                        f"(template has: {', '.join(sifs)})"
                    )
                if spoint != cp:
                    # Only OK when the template says the two points share that terminal.
                    shared = sifs[src["interface"]].get("shared_connection")
                    mine = {d.get("shared_connection") for d in cifs.values()}
                    if not shared or shared not in mine:
                        raise ConfigError(
                            f"{where}: from.point is {spoint} but controller_point is {cp}, "
                            f"and they don't share {src['interface']!r} in the controller template"
                        )
            if "field_interface" in dst and dst["field_interface"] not in fifs:
                raise ConfigError(f"{where}: field_interface {dst['field_interface']!r} not declared")
            if r.get("cable") is not None:
                c = r["cable"]
                if not isinstance(c, dict) or set(c) - {"_style"} != {"tag", "core"}:
                    raise ConfigError(f"{where}: cable must be {{tag, core}}, e.g. {{tag: CF-8-1, core: 1-white}}")
                if "terminal" in dst:
                    raise ConfigError(f"{where}: cable is for the wire out to the field device, "
                                      "but this route ends on a panel terminal")
                tag_, core = str(c["tag"]), str(c["core"])
                if tag_ not in cables:
                    raise ConfigError(f"{where}: cable {tag_!r} is not in cables.yml")
                ctype = str(cables[tag_]["type"])
                if core not in cable_types[ctype]["_cores"]:
                    raise ConfigError(f"{where}: cable {tag_} ({ctype}) has no core {core!r} "
                                      f"(has: {', '.join(cable_types[ctype]['_cores'])})")
                if (tag_, core) in cores_used:
                    raise ConfigError(f"{where}: core {core} of {tag_} is already used by {cores_used[(tag_, core)]}")
                cores_used[(tag_, core)] = where
                if core in cable_types[ctype]["_styles"]:
                    c["_style"] = cable_types[ctype]["_styles"][core]
                if core == "screen":
                    if "cut_back" not in dst:
                        raise ConfigError(f"{where}: a screen is earthed at the panel only, "
                                          "so the route must end with to: {cut_back: true}")
                    if "terminal" not in src or not layout.is_earth(src["terminal"]):
                        raise ConfigError(f"{where}: a screen must start on an earth terminal "
                                          "(a block with earth: true in terminal_block_info)")
            if "cut_back" in dst and (r.get("cable") or {}).get("core") != "screen":
                raise ConfigError(f"{where}: to: {{cut_back: true}} is for cable screens; "
                                  "add cable: {tag: ..., core: screen}")

            circuit = route_circuit(r, layout, ctrl_points, ctrl, where)
            for t in route_terminals(r):
                want = relay_pin_circuit(layout, t)
                if circuit and want and circuit != want:
                    what = "breaker" if is_breaker_pin(t) else "coil"
                    print(f"WARNING: {where}: {t} is a {what} pin on the {want} circuit, "
                          f"but this wire is {circuit} - check the supply", file=sys.stderr)

            terms = route_terminals(r)
            orders = [layout.order(t) for t in terms]
            if orders != sorted(orders):
                suggested = sorted(terms, key=layout.order)
                msg = (f"{where}: terminals are not in terminal_blocks order\n"
                       f"  current:   {terms}\n  suggested: {suggested}")
                if not ignore_order:
                    raise ConfigError(msg + "\n  (re-run with --ignore-terminal-order to draw anyway)")
                print("WARNING: " + msg, file=sys.stderr)

    for tag_, c in cables.items():
        if tag_ in (used_elsewhere or set()):
            continue
        if not any(t == tag_ for t, _ in cores_used):
            print(f"WARNING: cable {tag_} is in cables.yml but no wire uses it", file=sys.stderr)
        elif "screen" in cable_types[str(c["type"])]["_cores"] and (tag_, "screen") not in cores_used:
            print(f"WARNING: cable {tag_} has a screen but no wire earths it "
                  "(add a route with cable: {tag: ..., core: screen})", file=sys.stderr)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------
CABLE_FONT_PX = 6   # cable tag / core text under the wire label
CABLE_DY = 11       # offset from the wire label's top
# A cut-back screen always ends at the same place, whatever column its earth
# terminal is in: the tick sits CUT_BACK_FROM_FIELD left of the field device,
# with its labels centred CUT_BACK_LABEL_DX left of the tick (in line with
# the field-wire labels from the IO column).
CUT_BACK_FROM_FIELD = 106
CUT_BACK_LABEL_DX = 50.5
CUT_BACK_GAP = 8    # fallback: tick this far past the labels when the earth
                    # terminal is too far right for the fixed position
CUT_BACK_W, CUT_BACK_H = 2, 12   # the end tick
RELAY_PIN_STYLE = "fillColor=#FFF2CC;strokeColor=#B85450;rounded=1;"   # R1:A1 boxes
BREAKER_PIN_STYLE = "fillColor=#DAE8FC;strokeColor=#6C8EBF;rounded=1;"  # CB1:2 boxes


def render(points: dict, controllers: dict, ctrl_points: dict, layout: Layout,
           background: Path | None = None, title_fields: dict | None = None,
           revisions: list | None = None) -> Drawing:
    first = next(iter(controllers.values()))
    dwg = Drawing(first.get("drawing_name", "Field Connections"),
                  title_fields=title_fields, revisions=revisions)
    if background:
        dwg.add_background(background)
    terminals: dict[str, Box] = {}      # shared across the whole drawing
    shared: dict[tuple, Box] = {}       # (controller, shared_connection) -> box drawn first
    seen_routes: dict[tuple, str] = {}  # used only to warn about repeated routes
    L = layout
    x_type = L.origin_x + NAME_W + 13   # matches existing drawings (260 at origin 40)
    x_conn = x_type + TYPE_W

    y = L.origin_y
    for tag, p in points.items():
        ctrl = p["controller"]
        cp = p["controller_point"]["point"]
        tpl = ctrl_points[ctrl][cp]
        cifs = list((tpl.get("interfaces") or {}).items())
        fdev = p.get("field_device") or {}
        fifs = sorted((fdev.get("interfaces") or {}).items(), key=lambda kv: kv[1]["order"])
        wiring = list((p.get("wiring") or {}).items())

        # ---- controller side -------------------------------------------
        dwg.box(safe_id(ctrl, cp, "name"),
                f"<b>{p.get('equipment', '')} - {tag}</b><br>{p.get('description', '')}",
                L.origin_x, y, NAME_W, NAME_H, BOX + "align=left;strokeColor=none;")
        ctrl_conn: dict[str, Box] = {}
        for i, (iname, idef) in enumerate(cifs):
            # Shared terminal (e.g. "C 1/2" used by UI1 and UI2): draw it once,
            # the first time it appears, and reuse it for later points.
            skey = (ctrl, idef["shared_connection"]) if idef.get("shared_connection") else None
            if skey in shared:
                ctrl_conn[iname] = shared[skey]
                continue
            ry = y + i * L.row_h
            title = tpl.get("display_name", cp) if i == 0 else idef.get("display_name", short_name(iname))
            dwg.box(safe_id(ctrl, cp, iname, "type"), title, x_type, ry, TYPE_W, L.row_h,
                    BOX + "fontStyle=1;")
            ctrl_conn[iname] = dwg.box(
                safe_id(ctrl, cp, iname), idef.get("terminal", ""), x_conn, ry, CONN_W, L.row_h,
                BOX + "points=[[1,0.5,1,0,0]];", object_type="point", point_type=iname.upper())
            if skey:
                shared[skey] = ctrl_conn[iname]

        # ---- field device side -----------------------------------------
        if fifs:     # a point wired only inside the panel (e.g. to a relay) has none
            dwg.box(safe_id("dev", tag, "label"), fdev.get("label", tag),
                    L.field_x + FIELD_W, y, L.field_label_w, len(fifs) * L.row_h,
                    BOX + "strokeColor=none;")
        field_conn: dict[str, Box] = {}
        field_ids = set()
        for i, (iname, idef) in enumerate(fifs):
            field_conn[iname] = dwg.box(
                safe_id("dev", tag, iname), idef.get("label", iname.upper()),
                L.field_x, y + i * L.row_h, FIELD_W, L.row_h,
                BOX + "points=[[0,0.5,1,0,0]];", object_type="interface", interface_type=iname)
            field_ids.add(field_conn[iname].id)

        # ---- connections: pick a row for each, then draw ------------------
        # Rows are chosen so wires never run through another connection's
        # terminals, whatever order the wiring is written in points.yml:
        #   1. routes starting at the controller sit on that controller row,
        #   2. routes starting at a panel terminal take the row of the field
        #      terminal they land on, if it's free,
        #   3. otherwise the next row down where they don't overlap anything.
        def row_of(box: Box) -> int | None:
            k = round((box.y - y) / L.row_h)
            return k if 0 <= k and box.y < y + 1000 * L.row_h else None

        def start_box(src: dict) -> Box | None:
            if "point" not in src:
                return terminals.get(src["terminal"])
            sc = ctrl_points[ctrl][src["point"]]["interfaces"][src["interface"]].get("shared_connection")
            return shared[(ctrl, sc)] if sc and (ctrl, sc) in shared else ctrl_conn[src["interface"]]

        plans = []
        for idx, (rname, r) in enumerate(wiring):
            src, dst = r["from"], r["to"]
            sbox = start_box(src)
            x0 = sbox.x if sbox else L.terminal_x(src["terminal"])
            x1 = (L.field_x if "terminal" not in dst else L.terminal_x(dst["terminal"]) + TERM_W)
            prefer = None
            if "point" in src and sbox is not None:
                prefer = row_of(sbox)
            elif "field_interface" in dst:
                prefer = row_of(field_conn[dst["field_interface"]])
            # Placed in this order, each group in yml order: controller routes,
            # then other routes out to the field (screens included), then
            # panel-to-panel links, which fit in wherever is left.
            plans.append({"name": rname, "r": r, "span": (x0, x1), "prefer": prefer,
                          "rank": (0 if "point" in src else 1 if "terminal" not in dst else 2, idx)})

        taken: dict[int, list[tuple]] = {}     # row -> spans already used on it
        def free(row: int, span: tuple) -> bool:
            return all(span[1] <= a or span[0] >= b for a, b in taken.get(row, []))

        for plan in sorted(plans, key=lambda pl: pl["rank"]):
            cable = plan["r"].get("cable") or {}
            if cable.get("core") == "screen":
                # A screen goes on the row just under its cable's other cores.
                rows = [pl["row"] for pl in plans if "row" in pl
                        and (pl["r"].get("cable") or {}).get("tag") == cable.get("tag")]
                plan["prefer"] = max(rows) + 1 if rows else None
            candidates = ([plan["prefer"]] if plan["prefer"] is not None else []) + list(range(len(wiring) * 2 + 2))
            row = next(c for c in candidates if free(c, plan["span"]))
            taken.setdefault(row, []).append(plan["span"])
            plan["row"] = row

        for plan in plans:                     # draw in yml order (stable ids)
            rname, r = plan["name"], plan["r"]
            src, dst = r["from"], r["to"]
            if "point" in src:
                sdef = ctrl_points[ctrl][src["point"]]["interfaces"][src["interface"]]
                sc = sdef.get("shared_connection")
                start = ("shared", ctrl, sc) if sc else ("point", ctrl, src["point"], src["interface"])
            else:
                start = ("terminal", src["terminal"])
            if "terminal" in dst:
                end = ("terminal", dst["terminal"])
            elif "cut_back" in dst:
                end = ("cut_back", tag, rname)
            else:
                end = ("field", tag, dst["field_interface"])
            # Everything in points.yml is drawn. A route identical to an earlier
            # one is still drawn, but flagged in case it was entered by mistake.
            route_id = (start, tuple(r["via"]), tuple(map(str, r["labels"])), end)
            if route_id in seen_routes:
                print(f"WARNING: {tag}.wiring.{rname} is identical to {seen_routes[route_id]} "
                      "- drawn anyway; remove it from points.yml if it isn't needed", file=sys.stderr)
            else:
                seen_routes[route_id] = f"{tag}.wiring.{rname}"
            ry = y + plan["row"] * L.row_h
            key = f"{tag}.{rname}"

            def term(t: str) -> Box:
                if t not in terminals:
                    terminals[t] = dwg.box(safe_id("term", t), t, L.terminal_x(t),
                                           ry + (L.row_h - TERM_H) / 2, TERM_W, TERM_H,
                                           BOX + "fontSize=10;"
                                           + (RELAY_PIN_STYLE if is_relay_pin(t) else
                                              BREAKER_PIN_STYLE if is_breaker_pin(t) else "")
                                           + (COMMON_STROKE if L.is_common(t) else "")
                                           + (f"strokeColor={L.earth_stroke(t)};strokeWidth=2;"
                                              if L.is_earth(t) else ""))
                return terminals[t]

            chain = [start_box(src) or term(src["terminal"])]
            chain += [term(t) for t in r["via"]]
            if "field_interface" in dst:
                chain.append(field_conn[dst["field_interface"]])
            elif "cut_back" in dst:
                # Screen cut back and insulated at the device: a short tick
                # at a fixed distance left of the field device, on this
                # route's row (see CUT_BACK_FROM_FIELD).
                last = chain[-1]
                cut_x = L.field_x - CUT_BACK_FROM_FIELD
                cut_label_mid = cut_x - CUT_BACK_LABEL_DX
                if cut_label_mid - LABEL_W / 2 < last.right + CUT_BACK_GAP:
                    # Earth terminal too far right: labels just after it instead.
                    cut_label_mid = last.right + CUT_BACK_GAP + LABEL_W / 2
                    cut_x = cut_label_mid + LABEL_W / 2 + CUT_BACK_GAP
                chain.append(dwg.box(safe_id("cut", tag, rname), "",
                                     cut_x, ry + (L.row_h - CUT_BACK_H) / 2,
                                     CUT_BACK_W, CUT_BACK_H,
                                     "rounded=0;html=1;fillColor=#000000;strokeColor=#000000;"))
            else:
                chain.append(term(dst["terminal"]))
            strokes = segment_strokes(r, L, ctrl_points, ctrl, key)
            field_end = chain[-1].id if "terminal" not in dst else None
            cut_id = chain[-1].id if "cut_back" in dst else None

            for w_i, ((a, b), text, stroke) in enumerate(zip(zip(chain, chain[1:]), r["labels"], strokes)):
                if b.id in field_ids:
                    bend = L.field_x - L.field_jog          # tight to the field device
                elif "point" in src and a is chain[0]:
                    bend = a.right + L.field_jog            # tight to the controller
                else:
                    bend = None
                dwg.wire(a, b, key, bend_x=bend, extra_style=stroke)
                mid = cut_label_mid if b.id == cut_id else (a.right + b.x) / 2
                ya, yb = a.y + a.h / 2, b.y + b.h / 2
                # Label sits on the wire: its own row, or the row of an
                # existing straight wire it shares (e.g. a repeated route).
                line_y = ya if abs(ya - yb) < 0.5 else ry + L.row_h / 2
                if text not in (None, ""):
                    dwg.text(text, mid - LABEL_W / 2, line_y - LABEL_H, key, w_i)
                if r.get("cable") and b.id == field_end:
                    # Cable tag and core just under the field wire's label.
                    dwg.text(f'<font style="font-size: {CABLE_FONT_PX}px;">{cable_text(r["cable"])}</font>',
                             mid - LABEL_W / 2, line_y - LABEL_H + CABLE_DY, key, f"{w_i}.cable")

        # Block height = longest of controller rows, field rows, drawn connections.
        used_rows = max((pl["row"] + 1 for pl in plans), default=0)
        rows = max(len(cifs), len(fifs), used_rows, 1)
        y += max(L.pitch, rows * L.row_h + L.gap)

    return dwg


# --------------------------------------------------------------------------
# Terminal strip pages
# --------------------------------------------------------------------------
# Pages added after the points page, one per terminal block (X3, X4, X8...).
# Each level of a block is a column: single = A only, double = A and B,
# triple = A, B and C. Blocks that share a terminal_blocks_order and have
# 3 columns or fewer between them share a page (X3 + X4, X5 + X6).
# Earth blocks (earth: true, e.g. X0) always get a page of their own.
#
# Every terminal is listed in number order with each panel wire on it. Wires
# out to field devices are left off, unless the terminal has no panel wire
# (then the field wire is shown, e.g. X3-008 -> PT01-SRP-OAT-(24v)). A terminal with two or more wires is
# drawn taller so each wire lands on it:
#   normal:         [X4-001] ---- 48-001 ---- [X8-002B]   (strip terminal left)
#   reversed: true: [X8-001A] ---- 38-001 ---- [X3-001]   (strip terminal right)
#
# The columns are centred on the drawing area (layout.terminal_strip_area,
# default x 16 to 1386, the space left of the title block).
STRIP_GROUP_W = 368     # distance between columns
STRIP_TERM_DX = 272     # left box -> right box
STRIP_ROW = 22          # row pitch
STRIP_TITLE_Y, STRIP_HEAD_Y, STRIP_Y0 = 22, 60, 94
STRIP_SRC_TEXT_W = 110  # width of a non-terminal "other end" text
STRIP_COL_W = STRIP_TERM_DX + TERM_W


def wire_segments(points: dict, ctrl_points: dict, layout: "Layout") -> list[tuple]:
    """Every individual wire in points.yml as (end_a, end_b, label, stroke).
    An end is ("terminal", "X8-001A"), ("text", "UI1-C-(2)") for a controller
    terminal, ("relay", "R1:A1") for a relay pin, or ("field", "TT12-OAT-(+)")
    for a field device."""
    out = []
    for tag, p in points.items():
        ctrl = p["controller"]
        fifs = (p.get("field_device") or {}).get("interfaces") or {}
        for rname, r in (p.get("wiring") or {}).items():
            src, dst = r["from"], r["to"]
            strokes = segment_strokes(r, layout, ctrl_points, ctrl, f"{tag}.wiring.{rname}")
            if "point" in src:
                idef = ctrl_points[ctrl][src["point"]]["interfaces"][src["interface"]]
                ends = [("text", f"{src['point']}-{src['interface'][:1].upper()}-({idef.get('terminal', '?')})")]
            else:
                ends = [("terminal", src["terminal"])]
            ends += [("terminal", t) for t in r["via"]]
            if "terminal" in dst:
                ends.append(("terminal", dst["terminal"]))
            elif "cut_back" in dst:
                ends.append(("field", f"{tag}-(screen)"))
            else:
                flabel = fifs[dst["field_interface"]].get("label", dst["field_interface"].upper())
                ends.append(("field", f"{tag}-({flabel})"))
            # Relay pins are not strip terminals: on a strip page the far end
            # shows as text (R1:A1); the Relays page lists their wires.
            ends = [("relay", e[1]) if e[0] == "terminal" and is_relay_pin(e[1]) else e for e in ends]
            out += [(a, b, "" if lbl is None else str(lbl), st)
                    for (a, b), lbl, st in zip(zip(ends, ends[1:]), r["labels"], strokes)]
    return out


def rs485_segments(nets: list[dict], layout: "Layout") -> list[tuple]:
    """The wires landing on each rs485_networks terminals entry, in the same
    form as wire_segments, so those terminals appear on the strip pages.
    Panel wiring: the other end is the controller's bus terminal, e.g.
    CGM01-SA_COM-(2), or for the earth core carried straight through the
    controller, the screen of the cable on its far side, e.g. N1-1314-(screen).
    Cable wiring: the other end is the cable core, e.g. N1-1400-(SHD)."""
    out = []
    for net in nets:
        nodes, tags = net["nodes"], net["cables"]
        for i, n in enumerate(nodes):
            if n["kind"] != "term":
                continue
            first = i == 0
            k_nb = 1 if first else i - 1                  # neighbouring node
            hop = tags[0] if first else tags[i - 1]       # cable between them
            far = (tags[1] if len(tags) > 1 else None) if first else (tags[i - 2] if i >= 2 else None)
            nb = nodes[k_nb]
            for line in RS_LINES:
                t = n["terms"][line]
                if not t:
                    continue
                core_style = net["styles"][line]
                if not n["panel"] or nb["kind"] != "ctrl":
                    other = ("field", f"{hop}-({RS_GENERIC_LABEL[line]})")
                    out.append((("terminal", t), other, "", core_style))
                    continue
                land = net["land_earth"] if nb.get("land_earth") is None else nb["land_earth"]
                through = line not in nb["lines"] or (line == "shield" and not land)
                if through and far:
                    text = f"{far}-({'screen' if line == 'shield' else RS_GENERIC_LABEL[line]})"
                elif through:
                    text = f"{nb['tag']}-({RS_GENERIC_LABEL[line]})"
                else:
                    idef = nb["lines"][line]
                    text = f"{nb['tag']}-{idef.get('shape_point') or idef['name']}-({idef.get('terminal', '?')})"
                lbl = n["labels"].get(line) or wire_number_for(t)
                out.append((("terminal", t), ("text", text), lbl, rs_panel_style(layout, t, core_style)))
    return out


def terminal_style(layout: Layout, terminal: str) -> str:
    if is_breaker_pin(terminal):
        return BOX + "fontSize=10;" + BREAKER_PIN_STYLE
    m = TERMINAL_RE.match(str(terminal).upper())
    colour = str((layout.block_info.get(m["block"], {}) if m else {}).get("color", "")).lower()
    fill, font = COLOURS.get(colour, (colour, "#000000") if colour.startswith("#") else ("#FFFFFF", "#000000"))
    return (BOX + f"fontSize=10;fillColor={fill};fontColor={font};"
            + (COMMON_STROKE if layout.is_common(terminal) else ""))


def plan_strips(segments: list[tuple], layout: Layout) -> list[dict]:
    """Work out which strips to draw, their levels, terminals and wires."""
    used: dict[str, dict] = {}     # block -> {terminal name: [(other end, label)]}
    field: dict[str, dict] = {}    # same, wires out to field devices only
    for a, b, lbl, stroke in segments:
        for me, other in ((a, b), (b, a)):
            if me[0] != "terminal" or is_pin(me[1]):   # relay/breaker pins have their own pages
                continue
            t = str(me[1]).upper()
            if not TERMINAL_RE.match(t):
                if other[0] != "field":
                    print(f"NOTE: {me[1]} isn't in BLOCK-NUMBER form, left off the terminal strip pages",
                          file=sys.stderr)
                continue
            target = field if other[0] == "field" else used
            target.setdefault(TERMINAL_RE.match(t)["block"], {}).setdefault(me[1], []).append((other, lbl, stroke))
    # Field wiring is only shown on a terminal with no panel wiring, e.g. an
    # X3 supply wired straight to the device - otherwise it would be missing.
    for block, terms in field.items():
        for t, conns in terms.items():
            if not used.get(block, {}).get(t):
                used.setdefault(block, {})[t] = conns

    strips = []
    for block in sorted(used, key=lambda b: (layout.block_order.get(b, 99), b)):
        info = layout.block_info.get(block, {})
        written = {t: TERMINAL_RE.match(t.upper()) for t in used[block]}
        kind = str(info.get("type") or "").lower()
        if not kind:   # not described in terminal_block_info: go by the letters used
            top = max((m["level"] for m in written.values()), default="") or "A"
            kind = {"A": "single", "B": "double"}.get(top, "triple")
        if kind not in LEVELS:
            raise ConfigError(f"terminal_block_info.{block}.type must be one of "
                              f"{', '.join(LEVELS)} (got {kind!r})")
        levels = LEVELS[kind]
        for t, m in written.items():
            if len(levels) == 1 and m["level"] not in ("", "A"):
                raise ConfigError(f"{t}: {block} is a {kind} terminal block, so it has no level {m['level']}")
            if len(levels) > 1 and (not m["level"] or m["level"] not in levels):
                raise ConfigError(f"{t}: {block} is a {kind} terminal block - write the level "
                                  f"letter on the end ({', '.join(f'{t}{l}' for l in levels)})")
        commons = [TERMINAL_RE.match(str(c).upper()) for c in (info.get("commons") or [])]
        numbers = [int(m["num"]) for m in written.values()] + [int(m["num"]) for m in commons if m]
        pad = len(next(iter(written.values()))["num"])
        by_written = {(int(m["num"]), m["level"] or "A"): t for t, m in written.items()}

        rows = []                  # one entry per terminal number
        for n in range(1, max(numbers) + 1):
            cells = []
            for lvl in levels:
                name = by_written.get((n, lvl)) or (
                    f"{block}-{n:0{pad}d}" + (lvl if len(levels) > 1 else ""))
                cells.append((name, used[block].get(name, [])))
            rows.append(cells)
        name = f"{block} - {info['label']}" if info.get("label") else block
        strips.append({"block": block, "name": name, "levels": levels, "rows": rows,
                       "reversed": bool(info.get("reversed", False)),
                       "order": layout.block_order.get(block, 99),
                       "earth": bool(info.get("earth"))})
    return strips


def group_strip_pages(strips: list[dict]) -> list[list[dict]]:
    """Blocks with the same order share a page while they fit in 3 columns.
    Earth blocks (earth: true) always get a page of their own."""
    pages: list[list[dict]] = []
    for st in strips:
        last = pages[-1] if pages else None
        if (last and last[0]["order"] == st["order"]
                and not st["earth"] and not last[0]["earth"]
                and sum(len(x["levels"]) for x in last) + len(st["levels"]) <= 3):
            last.append(st)
        else:
            pages.append([st])
    return pages


def render_strips(dwg: Drawing, segments: list[tuple], layout: Layout,
                  background: Path | None, page_h: float = 1169) -> int:
    area_l, area_r = layout.strip_area
    pages = 0
    for group in group_strip_pages(plan_strips(segments, layout)):
        # Columns on this page: (strip, level index)
        cols = [(st, i) for st in group for i in range(len(st["levels"]))]
        total_w = (len(cols) - 1) * STRIP_GROUP_W + STRIP_COL_W
        x_left = (area_l + area_r) / 2 - total_w / 2
        base = "Terminal Strip " + " / ".join(st["name"] for st in group)
        # Title block Drawing Name: blocks only, e.g. "Terminal Strip X3 / X4"
        short = "Terminal Strip " + " / ".join(st["block"] for st in group)
        n_numbers = max(len(st["rows"]) for st in group)

        part, y, bottom = 0, None, page_h - 40
        for n in range(n_numbers):
            cells = [st["rows"][n][i] if n < len(st["rows"]) else None for st, i in cols]
            n_rows = max([1] + [len(c[1]) for c in cells if c])
            height = (n_rows - 1) * STRIP_ROW + TERM_H
            if y is None or y + height > bottom:      # start a (continuation) page
                part += 1
                suffix = f" ({part})" if part > 1 else ""
                title = base + suffix
                dwg.add_page(title, drawing_name=short + suffix)
                pages += 1
                if background:
                    dwg.add_background(background)
                    bottom = float(dwg.model.get("pageHeight", page_h)) - 40
                dwg.box(safe_id("strip_title", part), f"<b>{title}</b>", x_left,
                        STRIP_TITLE_Y, total_w, 32,
                        "text;html=1;strokeColor=none;fillColor=none;align=center;fontSize=14;")
                for c, (st, i) in enumerate(cols):
                    lvl = st["levels"][i]
                    if len(group) == 1:
                        head = f"{lvl} Terminals" if len(st["levels"]) > 1 else "Terminals"
                    else:
                        head = st["name"] + (f" - {lvl} Terminals" if len(st["levels"]) > 1 else "")
                    dwg.box(safe_id("strip_head", part, st["block"], lvl), head,
                            x_left + c * STRIP_GROUP_W, STRIP_HEAD_Y, STRIP_COL_W, 18,
                            "text;html=1;strokeColor=none;fillColor=none;align=center;")
                y = STRIP_Y0

            for c, cell in enumerate(cells):
                if cell is None:
                    continue
                st = cols[c][0]
                name, conns = cell
                gx = x_left + c * STRIP_GROUP_W
                # normal: strip terminal on the left; reversed: on the right
                tx, ox = (gx + STRIP_TERM_DX, gx) if st["reversed"] else (gx, gx + STRIP_TERM_DX)
                term = dwg.box(safe_id("strip", name), name, tx, y, TERM_W, height,
                               terminal_style(layout, name))
                seen: dict = {}
                for j, ((kind, other), lbl, stroke) in enumerate(conns):
                    cy = y + TERM_H / 2 + j * STRIP_ROW
                    # ids name the far end (plus a count for a repeated one), not
                    # the row, so adding a wire does not change the wires after it
                    nth = seen[other] = seen.get(other, -1) + 1
                    wkey = f"strip.{name}.{other}.{nth}"
                    sid = hash_id("strip_src", name, other, nth)
                    if kind == "terminal":
                        oth = dwg.box(sid, other, ox, cy - TERM_H / 2, TERM_W, TERM_H,
                                      terminal_style(layout, other))
                    else:
                        text_x = ox + TERM_W - STRIP_SRC_TEXT_W if st["reversed"] else ox
                        oth = dwg.box(sid, other, text_x, cy - TERM_H / 2, STRIP_SRC_TEXT_W, TERM_H,
                                      BOX + "fontSize=10;strokeColor=none;fillColor=none;"
                                      + ("align=right;" if st["reversed"] else "align=left;"))
                    frac = (cy - y) / height
                    if st["reversed"]:
                        dwg.wire(oth, term, wkey, entry_y=frac, extra_style=stroke)
                    else:
                        dwg.wire(term, oth, wkey, exit_y=frac, extra_style=stroke)
                    if lbl:
                        mid = gx + (TERM_W + STRIP_TERM_DX) / 2
                        dwg.text(lbl, mid - LABEL_W / 2, cy - LABEL_H, wkey)
            y += n_rows * STRIP_ROW
    return pages


# --------------------------------------------------------------------------
# Relays page
# --------------------------------------------------------------------------
# One page (more if needed) after the terminal strips, with every relay under
# relays: drawn from its library shape (relayTemplates/<type>.yml ->
# drawioTemplates/libraries/<shape>.drawio). Each wired pin gets a short lead
# to a vertical label listing what lands on it: "wire number -> far end".
# Pins in the top half of the shape lead upwards, the rest downwards.
RELAY_TITLE_Y = 22
RELAY_Y0 = 70            # top of the first row
RELAY_DESC_H = 34        # tag/description text above the top labels
RELAY_LEAD = 16          # pin dot -> label
RELAY_TEXT_H = 130       # length of a vertical pin label
RELAY_LINE_W = 13        # width of one line of a vertical label
RELAY_GAP_X = 90         # space between relays in a row
RELAY_ROW_GAP = 30
RELAY_TEXT = ("text;html=1;strokeColor=none;fillColor=none;horizontal=0;align=left;"
              "verticalAlign=middle;whiteSpace=nowrap;fontSize=10;spacing=0;" + FONT)


def relay_page_wires(segments: list[tuple]) -> dict:
    """R1:A1 -> [(far end text, wire number, stroke)] from wire_segments."""
    out: dict[str, list] = {}
    for a, b, lbl, stroke in segments:
        for me, other in ((a, b), (b, a)):
            if me[0] == "relay":
                out.setdefault(me[1], []).append((other[1], lbl, stroke))
    return out


def render_relays(dwg: Drawing, relays: dict, segments: list[tuple], layout: Layout,
                  background: Path | None, page_h: float = 1169) -> int:
    if not relays:
        return 0
    wires = relay_page_wires(segments)
    area_l, area_r = layout.strip_area
    pages, x, y, row_h, bottom = 0, None, None, 0.0, page_h - 40

    def new_page():
        nonlocal pages, x, y, bottom
        pages += 1
        name = "Relays" + (f" ({pages})" if pages > 1 else "")
        dwg.add_page(name)
        if background:
            dwg.add_background(background)
            bottom = float(dwg.model.get("pageHeight", page_h)) - 40
        dwg.box(safe_id("relay_title", pages), f"<b>{name}</b>", area_l, RELAY_TITLE_Y,
                area_r - area_l, 32, "text;html=1;strokeColor=none;fillColor=none;align=center;fontSize=14;")
        x, y = area_l + 40, RELAY_Y0

    for tag, rl in relays.items():
        shape = rl["shape"]
        w, h = (shape.w, shape.h) if shape else (160.0, 130.0)
        need_h = RELAY_DESC_H + 2 * (RELAY_LEAD + RELAY_TEXT_H) + h
        if x is None:
            new_page()
        elif x + w > area_r:                         # next row
            x, y, row_h = area_l + 40, y + row_h + RELAY_ROW_GAP, 0.0
        if y + need_h > bottom:
            new_page()
        row_h = max(row_h, need_h)
        pre = safe_id("relay", tag)
        coil = f"coil {rl['coil_circuit']}" if rl["coil_circuit"] else ""
        sub = ", ".join(s for s in (rl["type"], rl["model"], coil) if s)
        dwg.box(f"{pre}_desc", f"<b>{html.escape(tag)}</b> - {html.escape(rl['description'])}"
                f"<br><font style=\"font-size: 9px;\">{html.escape(sub)}</font>",
                x, y, max(w, 200), RELAY_DESC_H - 4,
                "text;html=1;strokeColor=none;fillColor=none;align=left;verticalAlign=top;fontSize=11;" + FONT)
        gy = y + RELAY_DESC_H + RELAY_LEAD + RELAY_TEXT_H
        if shape:
            fields = rs_fields({"tag": tag, "description": rl["description"], "model": rl["model"],
                                "type": rl["type"], "coil_circuit": rl["coil_circuit"]})
            place_rs_shape(dwg, shape, pre, x, gy, 1.0, "", fields)
            pins = {p: (f"{pre}_{cid}", x + px + pw / 2, gy + py + ph / 2, py + ph / 2 < h / 2)
                    for p, (cid, px, py, pw, ph) in shape.points.items()}
        else:
            # No library shape: a box with the coil pins on top and contacts below.
            dwg.box(f"{pre}_body", f"<b>{html.escape(tag)}</b>", x, gy, w, h, BOX + "verticalAlign=middle;")
            pins = {}
            top, low = rl["coil"], [p for p in rl["pins"] if p not in rl["coil"]]
            for row, plist in ((True, top), (False, low)):
                for i, p in enumerate(plist):
                    px = x + (i + 0.5) * w / len(plist)
                    py = gy if row else gy + h
                    pins[p] = (dwg.box(f"{pre}_pin_{safe_id(p)}", "", px - 3, py - 3, 6, 6,
                                       "ellipse;html=1;aspect=fixed;").id, px, py, row)
        for p in rl["pins"]:
            conns = wires.get(relay_pin(tag, p), [])
            if not conns or p not in pins:
                continue
            cid, cx, cy, up = pins[p]
            end_y = cy - 3 - RELAY_LEAD if up else cy + 3 + RELAY_LEAD
            lines = [f"{html.escape(l) if l else '-'} &gt; {html.escape(o)}" for o, l, _ in conns]
            tw = RELAY_LINE_W * len(lines)
            ty = end_y - RELAY_TEXT_H if up else end_y
            dwg.box(f"{pre}_lbl_{safe_id(p)}", "<br>".join(lines), cx - tw / 2, ty, tw, RELAY_TEXT_H,
                    RELAY_TEXT + ("" if up else "align=right;"))
            dwg.edge(f"{pre}_lead_{safe_id(p)}", "endArrow=none;html=1;rounded=0;strokeWidth=2;"
                     + (conns[0][2] or ""), source=cid, target_point=(cx, end_y))
        x += max(w, 200) + RELAY_GAP_X
    return pages


# --------------------------------------------------------------------------
# Breakers page
# --------------------------------------------------------------------------
# Every breaker under breakers:, grouped by voltage (layout.breaker_groups,
# default 240VAC, 24VAC, 24VDC, 12VDC; any other voltage gets its own group
# after those). Like a terminal strip page, each breaker is listed with what
# lands on each pin, but with two sides:
#
#   [supply] -- A1 -- [1] | CB2   | [2] -- 5-001 -- [X5-001]
#                         | 4A C  |     -- 5-002 -- [X5-002]
#
# Line pins (odd) on the left, load pins (even) on the right, one row per pole.
# Groups flow down three columns per page, onto more pages if needed.
BRK_WIRE = 80            # other end -> pin
BRK_PIN_W = 24
BRK_BODY_W = 96
BRK_TEXT_W = 110         # a far end that is not a terminal
BRK_MIN_H = 30           # smallest pole height
BRK_COL_W = TERM_W + BRK_WIRE + BRK_PIN_W + BRK_BODY_W + BRK_PIN_W + BRK_WIRE + TERM_W
BRK_COL_STEP = 456
BRK_COLS = 3
BRK_HEAD_H = 30          # voltage group heading
BRK_NAME_H = 16          # "CB1 - description" over each breaker
BRK_GAP = 18             # space under each breaker


def breaker_page_wires(segments: list[tuple]) -> dict:
    """CB1:2 -> [((kind, far end), wire number, stroke)]."""
    out: dict[str, list] = {}
    for a, b, lbl, stroke in segments:
        for me, other in ((a, b), (b, a)):
            if me[0] == "terminal" and is_breaker_pin(me[1]):
                out.setdefault(me[1], []).append((other, lbl, stroke))
    return out


def render_breakers(dwg: Drawing, breakers: dict, segments: list[tuple], layout: Layout,
                    background: Path | None, groups: list | None = None,
                    page_h: float = 1169) -> int:
    if not breakers:
        return 0
    wires = breaker_page_wires(segments)
    order = [breaker_voltage(g) for g in (groups or DEFAULT_BREAKER_GROUPS)]
    for b in breakers.values():
        if b["voltage"] not in order:
            order.append(b["voltage"])
    grouped = [(v, [b for b in breakers.values() if b["voltage"] == v]) for v in order]
    grouped = [(v, bs) for v, bs in grouped if bs]

    area_l, area_r = layout.strip_area
    total_w = (BRK_COLS - 1) * BRK_COL_STEP + BRK_COL_W
    x_left = (area_l + area_r) / 2 - total_w / 2
    pages, col, y, bottom = 0, BRK_COLS, 0.0, page_h - 40

    def pole_layout(b: dict) -> list[tuple]:
        """Per pole: (line pin, load pin, height, n rows)."""
        out = []
        for k in range(1, b["poles"] + 1):
            ln, ld = str(2 * k - 1), str(2 * k)
            n = max(len(wires.get(relay_pin(b["tag"], ln), [])),
                    len(wires.get(relay_pin(b["tag"], ld), [])), 1)
            out.append((ln, ld, max((n - 1) * STRIP_ROW + TERM_H, BRK_MIN_H), n))
        return out

    def block_h(b: dict) -> float:
        poles = pole_layout(b)
        return BRK_NAME_H + sum(p[2] for p in poles) + (len(poles) - 1) * 6 + BRK_GAP

    def next_column():
        nonlocal pages, col, y, bottom
        col += 1
        y = 70.0
        if col < BRK_COLS:
            return
        col = 0
        pages += 1
        name = "Breakers" + (f" ({pages})" if pages > 1 else "")
        dwg.add_page(name)
        if background:
            dwg.add_background(background)
            bottom = float(dwg.model.get("pageHeight", page_h)) - 40
        dwg.box(safe_id("brk_title", pages), f"<b>{name}</b>", x_left, 22, total_w, 32,
                "text;html=1;strokeColor=none;fillColor=none;align=center;fontSize=14;")

    def other_box(sid, kind, other, x_box, cy, left: bool) -> Box:
        if kind == "terminal":
            return dwg.box(sid, other, x_box, cy - TERM_H / 2, TERM_W, TERM_H, terminal_style(layout, other))
        tx = x_box + TERM_W - BRK_TEXT_W if left else x_box
        return dwg.box(sid, html.escape(other), tx, cy - TERM_H / 2, BRK_TEXT_W, TERM_H,
                       BOX + "fontSize=10;strokeColor=none;fillColor=none;"
                       + ("align=right;" if left else "align=left;"))

    for volts, bs in grouped:
        first = True
        for b in bs:
            need = block_h(b) + (BRK_HEAD_H if first else 0)
            if col >= BRK_COLS or y + need > bottom:
                next_column()
                first = True       # repeat the heading at the top of a new column
                need = block_h(b) + BRK_HEAD_H
            gx = x_left + col * BRK_COL_STEP
            if first:
                dwg.box(hash_id("brk_head", volts, pages, col), f"<b>{html.escape(volts)}</b>",
                        gx, y, BRK_COL_W, BRK_HEAD_H - 8,
                        "text;html=1;strokeColor=none;fillColor=none;align=center;fontSize=13;"
                        "verticalAlign=bottom;" + FONT)
                dwg.edge(hash_id("brk_head_line", volts, pages, col),
                         "endArrow=none;html=1;strokeWidth=1;",
                         source_point=(gx, y + BRK_HEAD_H - 6),
                         target_point=(gx + BRK_COL_W, y + BRK_HEAD_H - 6))
                y += BRK_HEAD_H
                first = False
            tag = b["tag"]
            pre = safe_id("brk", tag)
            dwg.box(f"{pre}_name", f"<b>{html.escape(tag)}</b>"
                    + (f" - {html.escape(b['description'])}" if b["description"] else ""),
                    gx, y, BRK_COL_W, BRK_NAME_H - 2,
                    "text;html=1;strokeColor=none;fillColor=none;align=left;verticalAlign=bottom;"
                    "fontSize=10;" + FONT)
            y += BRK_NAME_H
            x_lpin = gx + TERM_W + BRK_WIRE
            x_body = x_lpin + BRK_PIN_W
            x_rpin = x_body + BRK_BODY_W
            x_rother = x_rpin + BRK_PIN_W + BRK_WIRE
            poles = pole_layout(b)
            top = y
            for ln, ld, h, n in poles:
                for pin, left in ((ln, True), (ld, False)):
                    pbox = dwg.box(f"{pre}_pin_{pin}", pin, x_lpin if left else x_rpin, y,
                                   BRK_PIN_W, h, BOX + "fontSize=10;" + BREAKER_PIN_STYLE)
                    conns = wires.get(relay_pin(tag, pin), [])
                    first_cy = y + (h - (len(conns) - 1) * STRIP_ROW) / 2
                    seen: dict = {}
                    for j, ((kind, other), lbl, stroke) in enumerate(conns):
                        cy = first_cy + j * STRIP_ROW
                        nth = seen[other] = seen.get(other, -1) + 1
                        wkey = f"brk.{tag}.{pin}.{other}.{nth}"
                        sid = hash_id("brk_src", tag, pin, other, nth)
                        if left:
                            oth = other_box(sid, kind, other, gx, cy, True)
                            dwg.wire(oth, pbox, wkey, entry_y=(cy - y) / h, extra_style=stroke)
                            mid = gx + TERM_W + BRK_WIRE / 2
                        else:
                            oth = other_box(sid, kind, other, x_rother, cy, False)
                            dwg.wire(pbox, oth, wkey, exit_y=(cy - y) / h, extra_style=stroke)
                            mid = x_rpin + BRK_PIN_W + BRK_WIRE / 2
                        if lbl:
                            dwg.text(lbl, mid - LABEL_W / 2, cy - LABEL_H, wkey)
                y += h + 6
            y -= 6
            detail = " ".join(s for s in (b["rating"], b["curve"], f"{b['poles']}P") if s)
            dwg.box(f"{pre}_body", f"<b>{html.escape(tag)}</b><br>"
                    f"<font style=\"font-size: 9px;\">{html.escape(detail)}"
                    + (f"<br>{html.escape(b['model'])}" if b["model"] else "") + "</font>",
                    x_body, top, BRK_BODY_W, y - top,
                    BOX + "fontSize=10;verticalAlign=middle;strokeWidth=2;")
            y += BRK_GAP
    return pages


# --------------------------------------------------------------------------
# RS485 layout pages
# --------------------------------------------------------------------------
# One page per rs485_networks entry: the controllers in `order`, left to right,
# drawn with their library shape (drawioTemplates/libraries), joined by a
# cable symbol between each pair. Under each controller the four bus cores run
# as horizontal lines; at a controller each core leaves the incoming cable at a
# ferrule circle, goes up to the bus terminal and back down to the outgoing
# cable. The earth core (cable screen) is joined straight through instead and
# only lands on panel terminals, unless the network sets land_earth: true. An entry under `terminals` (only first or last in `order`) ends the
# run on panel terminals.
RS_LINES = ("shield", "common", "minus", "plus")       # top -> bottom on the page
RS_LIST_ORDER = ("shield", "common", "plus", "minus")  # terminals: [earth, common, +, -]
RS_ALIASES = {"shield": "shield", "earth": "shield", "screen": "shield", "power": "shield",
              "pwr": "shield", "common": "common", "com": "common",
              "minus": "minus", "-": "minus", "plus": "plus", "+": "plus"}
RS_ROLE_LINE = {"shield": "shield", "network_power": "shield", "shield_or_network_power": "shield",
                "network_common": "common", "data_minus": "minus", "data_plus": "plus"}
RS_COLOURS = {"shield": "#60A917", "common": "#FF3333", "minus": "#000000", "plus": "#B3B3B3"}
RS_GENERIC_LABEL = {"shield": "SHD", "common": "COM", "minus": "-", "plus": "+"}
RS_SCALE = 0.2594        # library shapes are drawn at this scale (SNC25152 lower tier -> 275 x 117)
RS_X0 = 160              # left edge of the first node in a row
RS_CONT_X = 60           # where a row continued from the row above starts its bus lines
RS_RIGHT = 1384          # nothing in a row goes right of this (title block starts at 1410)
RS_SINGLE_ROW_Y = 400    # top of the row when the network fits on one row
RS_TOP = 200             # top of the first row when there are several (clear of the note)
RS_ROW_PITCH = 260
RS_ROWS_PER_PAGE = 3
RS_LINE_DY = 43          # bottom of the tallest shape in the row -> first bus line
RS_LINE_PITCH = 10
RS_CIRCLE = 6
RS_CIRCLE_DX = 10        # outer bus terminal centre -> ferrule circle centre
RS_SHAPE_GAP = 25        # clear space between two controller shapes
RS_CABLE_SPAN = 160      # minimum distance between the circles either side of a cable
RS_TERM_LEAD = 190       # circles -> first end-of-run panel terminal
RS_TERM_PITCH = 19
RS_STUB = 200            # length of the bus lines that continue on the next row
# "To ..." / "From ..." under a cable cut at the end of a row: as far below the
# cable (bottom y0 + 33) as its tag is above it (tag y0 - 17 .. y0 - 3)
RS_TOFROM_DY = 33
RS_FREE_END = 70         # an unused core stops this far past the cable centre
RS_EDGE = "endArrow=none;html=1;rounded=0;edgeStyle=orthogonalEdgeStyle;jumpStyle=arc;jumpSize=6;"
RS_TEXT = "text;html=1;strokeColor=none;fillColor=none;align=center;verticalAlign=middle;fontSize=10;"
RS_CABLE_STYLE = ("shape=cylinder3;whiteSpace=wrap;html=1;boundedLbl=1;backgroundOutline=1;size=15;"
                  "rotation=-90;fillColor=none;strokeWidth=2;")
RS_CIRCLE_STYLE = "ellipse;whiteSpace=wrap;html=1;aspect=fixed;strokeWidth=1;"


@dataclass
class RsShape:
    """A controller shape from drawioTemplates/libraries: one group and its children."""
    path: Path
    cells: list           # the group element first, then its children
    group_id: str
    w: float
    h: float
    points: dict          # shape point name -> (cell id, x, y, w, h) inside the group
    brand_id: str | None  # the name strip ("Metasys ..."), relabelled with tag and MAC
    fields: bool = False  # labels use {placeholders}: filled in instead of the name strip


def _cell(el):
    return el if el.tag == "mxCell" else el.find("mxCell")


def _label(el) -> str:
    return (el.get("label") if el.tag == "object" else el.get("value")) or ""


# Placeholders in a library shape's labels, e.g. {tag}, {mac}, {baud}: filled
# from the controller or device entry and its RS485 network's settings.
RS_FIELD_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
# Other spellings of the network setting names, after lower-casing and _ for spaces
RS_FIELD_ALIASES = {"baud_rate": "baud", "baudrate": "baud", "databits": "data_bits",
                    "data_bit": "data_bits", "stopbit": "stop_bits", "stopbits": "stop_bits",
                    "stop_bit": "stop_bits", "rs485_mac_address": "mac", "mac_address": "mac"}


def rs_field_key(key) -> str:
    k = re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")
    return RS_FIELD_ALIASES.get(k, k)


def rs_fields(*maps: dict) -> dict:
    """Placeholder values from settings maps; later maps win. Only plain values."""
    out = {}
    for m in maps:
        for k, v in (m or {}).items():
            if v is not None and not isinstance(v, (dict, list)):
                out[rs_field_key(k)] = "yes" if v is True else "no" if v is False else str(v)
    return out


def _fill_fields(label: str, fields: dict, s: float) -> str:
    """Fill {placeholders} (unknown ones become blank) and shrink inline font
    sizes with the shape."""
    out = RS_FIELD_RE.sub(lambda m: html.escape(fields.get(rs_field_key(m.group(1)), "")), label)
    return re.sub(r"(font-size:\s*)([0-9.]+)px",
                  lambda m: f"{m.group(1)}{max(1.0, round(float(m.group(2)) * s * 2) / 2):g}px", out)


def load_rs_shape(path: Path) -> RsShape:
    src = ET.parse(path).getroot()
    root = src.find(".//root")
    if root is None:
        raise ConfigError(f"{path}: not an uncompressed draw.io file "
                          "(in draw.io: File > Properties > untick Compressed, then save)")
    elems = list(root)
    group = next((e for e in elems if _cell(e) is not None and _cell(e).get("parent") == "1"
                  and (_cell(e).get("style") or "").startswith("group")), None)
    if group is None:
        raise ConfigError(f"{path}: no group shape found (the controller must be one grouped shape)")
    gid = group.get("id")
    kids = [e for e in elems if _cell(e) is not None and _cell(e).get("parent") == gid]
    geo = _cell(group).find("mxGeometry")
    points, brand = {}, None
    for e in kids:
        g = _cell(e).find("mxGeometry")
        box = tuple(float(g.get(k, 0)) for k in ("x", "y", "width", "height"))
        if e.tag == "object" and e.get("point"):
            points[e.get("point")] = (e.get("id"), *box)
        if brand is None and re.search(r"font-size:\s*20px", _label(e)):
            brand = e.get("id")
    fields = any(RS_FIELD_RE.search(_label(e)) for e in kids)
    return RsShape(path, [group] + kids, gid, float(geo.get("width")), float(geo.get("height")),
                   points, None if fields else brand, fields)


def _scale_style(style: str, s: float, is_group: bool) -> str:
    """Shrink text and spacing with the shape. Stroke widths stay as they are."""
    if is_group:
        return style

    def sc(m):
        v = float(m.group(2)) * s
        return f"{m.group(1)}={max(1.0, round(v * 2) / 2):g}"
    keys = "fontSize|spacingLeft|spacingRight|spacingTop|spacingBottom|spacing"
    if "absoluteArcSize=1" in style:
        keys += "|arcSize"
    out = re.sub(rf"(?<![A-Za-z])({keys})=([0-9.]+)", sc, style)
    if "fontSize=" not in out:
        out += f"fontSize={max(1.0, round(11 * s * 2) / 2):g};"
    return out


def place_rs_shape(dwg: Drawing, shape: RsShape, prefix: str, gx: float, gy: float,
                   s: float, brand_html: str, fields: dict | None = None) -> dict:
    """Copy the shape onto the page at (gx, gy), scaled by s. Returns
    shape point name -> (new cell id, centre x, bottom y) in page units."""
    ren = {e.get("id"): f"{prefix}_{e.get('id')}" for e in shape.cells}
    for src in shape.cells:
        old = src.get("id")
        el = deepcopy(src)
        el.set("id", ren[old])
        cell = _cell(el)
        cell.set("parent", ren.get(cell.get("parent"), "1"))
        cell.set("style", _scale_style(cell.get("style") or "", s, old == shape.group_id))
        g = cell.find("mxGeometry")
        if old == shape.group_id:
            vals = {"x": gx, "y": gy, "width": shape.w * s, "height": shape.h * s}
        else:
            vals = {k: float(g.get(k, 0)) * s for k in ("x", "y", "width", "height")}
        for k, v in vals.items():
            g.set(k, num(round(v, 3)))
        if old != shape.brand_id and (RS_FIELD_RE.search(_label(src)) or "font-size" in _label(src)):
            # fill {placeholders} and shrink inline font sizes with the shape
            filled = _fill_fields(_label(src), fields or {}, s)
            if el.tag == "object":
                el.set("label", filled)
            else:
                cell.set("value", filled)
        elif old == shape.brand_id:
            if el.tag == "object":
                el.set("label", brand_html)
            else:
                cell.set("value", brand_html)
        dwg.root.append(el)
        dwg.ids.add(ren[old])
    return {name: (ren[cid], gx + (x + w / 2) * s, gy + (y + h) * s)
            for name, (cid, x, y, w, h) in shape.points.items()}


def place_generic_shape(dwg: Drawing, prefix: str, gx: float, gy: float,
                        label_html: str, labels: dict) -> tuple[float, float, dict]:
    """A plain box for controllers and devices with no library shape: the
    label and their bus terminals (up to four) along the bottom edge."""
    w, h, tw, th = 150.0, 60.0, 20.0, 14.0
    lines = [l for l in RS_LINES if l in labels]
    dwg.box(f"{prefix}_body", label_html, gx, gy, w, h,
            "rounded=1;whiteSpace=wrap;html=1;arcSize=6;fillColor=#E6E6E6;strokeColor=#666666;"
            "strokeWidth=2;verticalAlign=top;fontSize=8;")
    out = {}
    x = gx + w / 2 - len(lines) * tw / 2
    for line in lines:
        id_ = f"{prefix}_{line}"
        dwg.box(id_, labels[line], x, gy + h - th, tw, th,
                BOX + "fontSize=7;fillColor=#FFFFFF;points=[[0.5,1,0,0,0]];")
        out[line] = (id_, x + tw / 2, gy + h)
        x += tw
    return w, h, out


def _rs_terminals(value, where: str) -> tuple[dict, str, dict]:
    """[earth, common, +, -] list or {earth: .., common: .., plus: .., minus: ..,
    wiring: panel|cable, labels: {earth: ..}} -> ({line: terminal or None},
    wiring, {line: wire label}). '-', '' and ~ mean not used."""
    def clean(v):
        v = None if v is None else str(v).strip()
        return None if v in (None, "", "-") else v
    if isinstance(value, list):
        if len(value) != 4:
            raise ConfigError(f"{where}: give 4 terminals [earth, common, +, -], "
                              f"using - for one that is not used (got {len(value)})")
        return {line: clean(v) for line, v in zip(RS_LIST_ORDER, value)}, "panel", {}
    if isinstance(value, dict):
        out = dict.fromkeys(RS_LINES)
        wiring, labels = str(value.get("wiring", "panel")).strip().lower(), {}
        if wiring not in ("panel", "cable"):
            raise ConfigError(f"{where}.wiring: use panel (panel wiring from the controller) or cable")
        for k, v in (value.get("labels") or {}).items():
            line = RS_ALIASES.get(str(k).strip().lower())
            if not line:
                raise ConfigError(f"{where}.labels: unknown core {k!r} (use earth, common, plus, minus)")
            labels[line] = str(v)
        if "terminals" in value:           # {terminals: [earth, common, +, -], wiring: ...}
            out = _rs_terminals(value["terminals"], f"{where}.terminals")[0]
        for k, v in value.items():
            if k in ("wiring", "labels", "terminals"):
                continue
            line = RS_ALIASES.get(str(k).strip().lower())
            if not line:
                raise ConfigError(f"{where}: unknown core {k!r} (use earth, common, plus, minus, "
                                  "wiring, labels)")
            out[line] = clean(v)
        return out, wiring, labels
    raise ConfigError(f"{where}: must be a list [earth, common, +, -] or a map")


def _rs_bus(tpl: dict, bus: str, tpl_path: Path, where: str) -> dict:
    nets = tpl.get("networks") or {}
    if bus in nets:
        net = nets[bus]
    else:   # sa_bus also finds a combined sa_fc_bus
        first = bus.split("_")[0]
        found = [k for k in nets if first in str(k).split("_")]
        if len(found) != 1:
            raise ConfigError(f"{where}: template {tpl_path.name} has no network {bus!r} "
                              f"(it has: {', '.join(nets) or 'none'})")
        net = nets[found[0]]
    lines = {}
    for iname, idef in (net.get("interfaces") or {}).items():
        line = RS_ROLE_LINE.get((idef or {}).get("role"))
        if line:
            lines[line] = dict(idef, name=iname)
    missing = [l for l in RS_LINES if l not in lines]
    if missing:
        raise ConfigError(f"{where}: template {tpl_path.name} network {bus!r} needs interfaces with "
                          "roles for " + ", ".join(missing) + " (roles: shield or network_power, "
                          "network_common, data_minus, data_plus)")
    return lines


def _rs_device_bus(tpl: dict, bus: str, tpl_path: Path, where: str) -> dict:
    """A device's RS485 terminals: the template network named like the RS485
    network's bus, else its only network. Any of the four roles may be left
    out; a core with no terminal on the device passes straight through it."""
    nets = tpl.get("networks") or {}
    if bus in nets:
        net = nets[bus]
    elif len(nets) == 1:
        net = next(iter(nets.values()))
    else:
        raise ConfigError(f"{where}: device template {tpl_path.name} has "
                          + (f"networks {', '.join(nets)} and none is called {bus!r}" if nets
                             else "no networks: section"))
    lines = {}
    for iname, idef in ((net or {}).get("interfaces") or {}).items():
        line = RS_ROLE_LINE.get((idef or {}).get("role"))
        if line:
            if line in lines:
                raise ConfigError(f"{where}: device template {tpl_path.name}: two interfaces have "
                                  f"the {line} role ({lines[line]['name']}, {iname})")
            lines[line] = dict(idef, name=iname)
    if not ({"plus", "minus"} & set(lines)):
        raise ConfigError(f"{where}: device template {tpl_path.name} needs interfaces with roles "
                          "data_plus and data_minus (also network_common and shield if it has them)")
    return lines


def _rs_core_styles(cfg: dict, where: str, cables: dict, cable_types: dict) -> dict:
    """Line -> edge style. From the cable type (cable_type:, or cable: naming a
    cables.yml entry) and cores: [+, -, Comm]; colours: overrides any line."""
    styles = {line: f"strokeColor={c};" for line, c in RS_COLOURS.items()}
    ctype = cfg.get("cable_type")
    if cfg.get("cable") is not None:
        tag = str(cfg["cable"])
        if tag not in cables:
            raise ConfigError(f"{where}.cable: {tag!r} is not in cables.yml (or use cable_type:)")
        ctype = cables[tag]["type"]
    if ctype is not None:
        ctype = str(ctype)
        if ctype not in cable_types:
            hint = (f" - {ctype} is a cable in cables.yml, so write cable: {ctype} instead"
                    if ctype in cables else "")
            raise ConfigError(f"{where}: cable type {ctype!r} is not in the cable type library "
                              f"(have: {', '.join(cable_types) or 'none'}){hint}")
        spec = cable_types[ctype]
        names = [n for n in spec["_cores"] if n != "screen"]
        order = cfg.get("cores")
        if not isinstance(order, list) or len(order) != len(names):
            raise ConfigError(f"{where}.cores: list what each of {ctype}'s {len(names)} cores "
                              f"({', '.join(names)}) carries, in that order, e.g. [+, -, common]")
        seen = {}
        for name, role in zip(names, order):
            line = RS_ALIASES.get(str(role).strip().lower())
            if not line:
                raise ConfigError(f"{where}.cores: unknown core use {role!r} (use +, -, common or earth)")
            if line in seen:
                raise ConfigError(f"{where}.cores: {role} is given to both {seen[line]} and {name}")
            seen[line] = name
            styles[line] = spec["_styles"].get(name) or colour_style(name, f"{where}: core {name}")
        if "shield" not in seen and "screen" not in spec["_cores"]:
            raise ConfigError(f"{where}: cable type {ctype} has no screen for the earth core; "
                              "add earth to cores, or screen: true to the cable type")
        missing = [l for l in ("common", "minus", "plus") if l not in seen]
        if missing:
            raise ConfigError(f"{where}.cores: no core carries " + ", ".join(missing))
    elif cfg.get("cores") is not None:
        raise ConfigError(f"{where}.cores: needs cable_type: (or cable:) to say which cable it describes")
    for k, v in (cfg.get("colours") or {}).items():
        line = RS_ALIASES.get(str(k).lower())
        if not line:
            raise ConfigError(f"{where}.colours: unknown core {k!r} (use earth, common, plus, minus)")
        styles[line] = colour_style(v, f"{where}.colours.{k}")
    return styles


RS_NETWORK_KEYS = {"order", "bus", "terminals", "cables", "cable_prefix", "cable_type", "cable",
                   "cores", "colours", "drawing_name", "land_earth"}


def load_rs485_networks(project: dict, controllers: dict, ctrl_tpl: dict,
                        shape_dirs: list[Path], cables: dict | None = None,
                        cable_types: dict | None = None, devices: dict | None = None,
                        dev_tpl: dict | None = None) -> list[dict]:
    devices, dev_tpl = devices or {}, dev_tpl or {}
    raw = project.get("rs485_networks") or {}
    if not isinstance(raw, dict):
        raise ConfigError("rs485_networks: must be a map of network name -> settings")
    nets, shapes = [], {}
    for idx, (name, cfg) in enumerate(raw.items(), start=1):
        where = f"rs485_networks.{name}"
        if isinstance(cfg, list):
            cfg = {"order": cfg}
        if not isinstance(cfg, dict) or not isinstance(cfg.get("order"), list) or not cfg["order"]:
            raise ConfigError(f"{where}: needs order: [controller, controller, ..., terminals]")
        for k in ("devices", "non-controllerDevices"):
            if k in cfg:
                raise ConfigError(f"{where}.{k}: devices are defined at the top level (devices:, "
                                  "next to controllers:) and placed on the network by listing "
                                  "their tag in order:")
        bus = str(cfg.get("bus", "sa_bus"))
        # Plain values on the network (baud, data_bits, parity, stop_bits...) can be
        # shown on a library shape through {placeholders}.
        net_settings = {k: v for k, v in cfg.items()
                        if k not in RS_NETWORK_KEYS and not isinstance(v, (dict, list))}
        term_cfg = cfg.get("terminals") or {}
        if not isinstance(term_cfg, dict):
            raise ConfigError(f"{where}.terminals: must be a map, e.g. terminals-1: [X0-001, -, -, -]")
        styles = _rs_core_styles(cfg, where, cables or {}, cable_types or {})

        nodes, seen = [], set()
        for i, entry in enumerate(cfg["order"]):
            entry = str(entry)
            if entry in seen:
                raise ConfigError(f"{where}.order: {entry} is listed twice")
            seen.add(entry)
            if entry in term_cfg:
                if 0 < i < len(cfg["order"]) - 1:
                    raise ConfigError(f"{where}.order: terminals {entry} can only be first or last")
                terms, wiring, labels = _rs_terminals(term_cfg[entry], f"{where}.terminals.{entry}")
                if not any(terms.values()):
                    raise ConfigError(f"{where}.terminals.{entry}: no terminal given")
                nodes.append({"kind": "term", "tag": entry, "terms": terms,
                              "panel": wiring == "panel", "labels": labels})
            elif entry in controllers or entry in devices:
                is_dev = entry in devices
                cfg_n = (devices if is_dev else controllers)[entry]
                tpl_path, tpl = (dev_tpl if is_dev else ctrl_tpl)[entry]
                lines = (_rs_device_bus if is_dev else _rs_bus)(tpl, bus, tpl_path, f"{where}: {entry}")
                shape_name = (tpl.get("drawing") or {}).get("shape")
                names = [shape_name] if shape_name else [f"{tpl_path.stem}_Lower", tpl_path.stem]
                path = next((d / f"{n}.drawio" for n in names for d in shape_dirs
                             if (d / f"{n}.drawio").is_file()), None)
                if shape_name and path is None:
                    raise ConfigError(f"{where}: {entry}'s template asks for shape {shape_name!r} but "
                                      f"{shape_name}.drawio is not in "
                                      + ", ".join(str(d) for d in shape_dirs))
                shape = None
                if path:
                    shape = shapes.get(path) or load_rs_shape(path)
                    shapes[path] = shape
                    for line, idef in lines.items():
                        sp = idef.get("shape_point")
                        if not sp or sp not in shape.points:
                            raise ConfigError(
                                f"{where}: {entry}: template {tpl_path.name} interface {idef['name']} "
                                + (f"shape_point {sp!r} is not a point on {path.name}" if sp else
                                   f"needs shape_point: (the point name on {path.name})"))
                else:
                    print(f"NOTE: {where}: no library shape for {entry} ({tpl_path.stem}); "
                          "drawing a plain box", file=sys.stderr)
                mac = cfg_n.get("rs485_mac_address")
                land = cfg_n.get("land_earth") if is_dev else None
                if land is not None and not isinstance(land, bool):
                    raise ConfigError(f"devices.{entry}.land_earth: use true or false")
                if land and "shield" not in lines:
                    print(f"NOTE: {where}: {entry} has land_earth: true but its template has no "
                          "shield terminal, so the earth core passes through it", file=sys.stderr)
                fields = rs_fields(net_settings, {k: v for k, v in cfg_n.items() if k != "template"},
                                   {"tag": entry, "mac": "" if mac is None else mac})
                nodes.append({"kind": "ctrl", "tag": entry, "lines": lines, "shape": shape,
                              "mac": mac, "description": cfg_n.get("description"),
                              "device": is_dev, "land_earth": land, "fields": fields})
            else:
                raise ConfigError(f"{where}.order: {entry} is not a controller, a device or an "
                                  "entry under terminals")
        if not any(n["kind"] == "ctrl" for n in nodes):
            raise ConfigError(f"{where}.order: needs at least one controller or device")

        macs = {}
        for n in nodes:
            if n["kind"] == "ctrl" and n["mac"] is not None:
                if n["mac"] in macs:
                    print(f"WARNING: {where}: {n['tag']} and {macs[n['mac']]} both have MAC address "
                          f"{n['mac']}", file=sys.stderr)
                macs[n["mac"]] = n["tag"]

        hops = len(nodes) - 1
        tags = cfg.get("cables")
        if tags is not None:
            if not isinstance(tags, list) or len(tags) != hops:
                raise ConfigError(f"{where}.cables: give one cable tag per gap in order ({hops})")
            tags = [str(c) for c in tags]
        else:
            # network_2 -> N2; a name with no number uses its place in rs485_networks
            m = re.search(r"(\d+)$", str(name))
            prefix = cfg.get("cable_prefix") or f"N{m.group(1) if m else idx}"
            ids = [n["mac"] if n["kind"] == "ctrl" and n["mac"] is not None
                   else 0 if n["kind"] == "term" else n["tag"] for n in nodes]
            # MAC addresses always two digits: SNC02 (7) -> SNC01 (6) is N3-0706,
            # and a terminals entry is 00
            two = lambda v: f"{int(v):02d}" if str(v).isdigit() else str(v)
            tags = [f"{prefix}-{two(a)}{two(b)}" for a, b in zip(ids, ids[1:])]
        nets.append({"name": name, "nodes": nodes, "cables": tags, "styles": styles,
                     "land_earth": bool(cfg.get("land_earth", False)),
                     "drawing_name": cfg.get("drawing_name") or f"RS485 Layout - {name}"})
    return nets


def _rs_brand(node: dict, narrow: bool = False) -> str:
    """Name strip text: tag and MAC address (shortened on narrow shapes)."""
    tag = html.escape(str(node["tag"]))
    if node["mac"] is None:
        return f'<b><font style="font-size: 10px;">{tag}</font></b>'
    if narrow:
        return (f'<b><font style="font-size: 8px;">{tag} -&nbsp;</font></b>'
                f'<span style="font-size: 6px;">MAC: {node["mac"]}</span>')
    return (f'<b><font style="font-size: 10px;">{tag} -&nbsp;</font></b>'
            f'<span style="font-size: 7px;">MAC Address: {node["mac"]}</span>')


def _rs_size(node: dict, s: float) -> tuple[float, float, list[float]]:
    """Width, height and bus terminal centre x offsets of a controller node."""
    if node["shape"] is None:
        k = len(node["lines"])
        return 150.0, 60.0, [75 - 10 * k + 10 + 20 * i for i in range(k)]
    sh = node["shape"]
    xs = []
    for idef in node["lines"].values():
        _, x, _, w, _ = sh.points[idef["shape_point"]]
        xs.append((x + w / 2) * s)
    return sh.w * s, sh.h * s, xs


def plan_rs485_rows(nodes: list, s: float) -> list[list[dict]]:
    """Give every node an x (and its terminal / circle x) and split into rows."""
    rows, row = [], []
    prev = None
    for i, n in enumerate(nodes):
        last = i == len(nodes) - 1
        limit = RS_RIGHT if last else RS_RIGHT - RS_STUB + 60
        for attempt in (0, 1):
            fresh = not row
            if n["kind"] == "ctrl":
                w, h, xs = _rs_size(n, s)
                lc, rc = min(xs) - RS_CIRCLE_DX, max(xs) + RS_CIRCLE_DX
                if fresh and prev is None:
                    x = RS_X0
                elif fresh:         # continued from the row above
                    x = RS_CONT_X + RS_CABLE_SPAN + 40 - lc
                elif prev["kind"] == "term":
                    x = max(prev["right"] + RS_SHAPE_GAP, prev["out_x"] + RS_TERM_LEAD - lc)
                else:
                    x = max(prev["x"] + prev["w"] + RS_SHAPE_GAP, prev["out_x"] + RS_CABLE_SPAN - lc)
                place = dict(n, x=x, w=w, h=h, in_x=x + lc, out_x=x + rc, right=x + w)
            else:
                used = sorted((t for t in n["terms"].values() if t), key=str)
                if fresh and prev is None:     # run starts on terminals: line up with continued rows
                    first = RS_CONT_X + 6
                elif fresh:
                    first = RS_CONT_X + RS_TERM_LEAD
                else:
                    first = prev["out_x"] + RS_TERM_LEAD
                tx = {t: first + k * RS_TERM_PITCH for k, t in enumerate(used)}
                right = first + (len(used) - 1) * RS_TERM_PITCH + TERM_H / 2
                place = dict(n, x=first - TERM_H / 2, w=right - first + TERM_H / 2, h=TERM_W,
                             tx=tx, in_x=first, out_x=right, right=right)
            if place["right"] <= limit or fresh or attempt:
                break
            rows.append(row)
            row = []
        row.append(place)
        prev = place
    rows.append(row)
    return rows


def wire_number_for(terminal: str) -> str:
    """Panel wire number of a wire landing on a terminal: the name without its
    leading letters (X0-001 -> 0-001), as in the panel wire number rule."""
    return re.sub(r"^[A-Za-z]+", "", str(terminal))


def rs_panel_style(layout: Layout, terminal: str, core_style: str) -> str:
    """Panel wire colour: the terminal block's circuit, else the earth colour on
    an earth block, else the core's own colour."""
    info = layout.block_info.get(terminal_block(terminal), {})
    if info.get("circuit") and str(info["circuit"]) in layout.circuits:
        return layout.circuits[str(info["circuit"])]
    if info.get("earth"):
        return f"strokeColor={layout.earth_stroke(terminal)};"
    return core_style


def render_rs485(dwg: Drawing, net: dict, layout: Layout, background: Path | None,
                 note: Path | None, s: float) -> int:
    # Cell ids leave out the network name (each network has its own pages), so
    # renaming a network does not make everything look new to revision clouds.
    rows = plan_rs485_rows(net["nodes"], s)
    styles = net["styles"]
    pages = 0
    single = len(rows) == 1
    note_cells = []
    if note:
        nroot = ET.parse(note).getroot().find(".//root")
        if nroot is None:
            raise ConfigError(f"{note}: not an uncompressed draw.io file")
        note_cells = [e for e in nroot if e.get("id") not in ("0", "1")]

    # every node gets: per line the cell id where cores arrive / leave
    ends: dict[int, dict] = {}
    flat = [n for r in rows for n in r]
    row_of = {k: r_i for r_i, r in enumerate(rows) for k, n in enumerate(flat) if n in r}
    line_y_of: dict[int, list] = {}
    def cable(cx, y0, tag, key):
        mid = y0 + 1.5 * RS_LINE_PITCH
        dwg.box(safe_id("rs485", key, "cable"), "", cx - 18, mid - 50, 36, 100, RS_CABLE_STYLE)
        dwg.box(safe_id("rs485", key, "cable_tag"), html.escape(tag),
                cx - LABEL_W / 2, y0 - 17, LABEL_W, LABEL_H, RS_TEXT + FONT)

    def core(key, line, y, src, dst, free_src_x, free_dst_x):
        """One core: src/dst are (cell id, x, is_panel_terminal) or None for a
        free end at free_src_x / free_dst_x."""
        st, pts, kw = RS_EDGE + styles[line], [], {}
        if src:
            sid, sx, s_term = src
            st += "exitX=0;exitY=0.5;" if s_term else "exitX=1;exitY=0.5;"
            kw["source"] = sid
            if s_term:
                pts.append((sx, y))
        else:
            kw["source_point"] = (free_src_x, y)
        if dst:
            did, dx, d_term = dst
            st += "entryX=0;entryY=0.5;"
            kw["target"] = did
            if d_term:
                pts.append((dx, y))
        else:
            kw["target_point"] = (free_dst_x, y)
        dwg.edge(hash_id("rs_w", key, line), st, points=pts, **kw)

    def draw_hop(k: int, part: str):
        """Cable k joins flat[k] -> flat[k+1]. part 'full': both on this row;
        'a': the stub leaving flat[k] at the end of its row; 'b': the start of
        the next row coming into flat[k+1]."""
        a, b, tag = flat[k], flat[k + 1], net["cables"][k]
        key = safe_id("hop", a["tag"], b["tag"])   # not its index: inserting a node renumbers
        term = a if a["kind"] == "term" else b if b["kind"] == "term" else None
        if term is not None and term["panel"]:
            # Panel wiring between a controller and its panel terminals: no
            # cable, just the landed cores, each with its wire number.
            ly = line_y_of[k] if part != "b" else line_y_of[k + 1]
            x0 = a["out_x"] if part != "b" else RS_CONT_X
            x1 = b["in_x"] if part != "a" else min(a["out_x"] + RS_STUB, RS_RIGHT + 20)
            landed = [l for l in RS_LINES if term["terms"][l]]
            for j, line in enumerate(landed):
                t = term["terms"][line]
                src = ends[k]["out"].get(line) if part != "b" else None
                dst = ends[k + 1]["in"].get(line) if part != "a" else None
                if src is None and dst is None:
                    continue
                saved = styles[line]
                styles[line] = rs_panel_style(layout, t, saved)
                core(key + part, line, ly[line], src, dst, x0, x1)
                styles[line] = saved
                text = term["labels"].get(line) or wire_number_for(t)
                lx = (x0 + x1) / 2 - LABEL_W / 2 + (j - (len(landed) - 1) / 2) * (LABEL_W + 4)
                dwg.box(safe_id("rs485", key, part, line, "wire_no"), html.escape(text),
                        lx, ly[line] - LABEL_H + 2, LABEL_W, LABEL_H, RS_TEXT + FONT)
            return
        if part == "full":
            la = line_y_of[k]
            cx = (a["out_x"] + b["in_x"]) / 2
            cable(cx, la["shield"], tag, key)
            for line in RS_LINES:
                src, dst = ends[k]["out"][line], ends[k + 1]["in"][line]
                if src or dst:
                    core(key, line, la[line], src, dst, cx - RS_FREE_END, cx + RS_FREE_END)
        elif part == "a":
            la = line_y_of[k]
            a_end = min(a["out_x"] + RS_STUB, RS_RIGHT + 20)
            cable((a["out_x"] + a_end) / 2, la["shield"], tag, key + "a")
            dwg.box(safe_id("rs485", key, "to"), f"To {html.escape(b['tag'])}",
                    a_end - 110, la["shield"] + RS_TOFROM_DY, 110, LABEL_H, RS_TEXT + "align=right;" + FONT)
            for line in RS_LINES:
                if ends[k]["out"][line]:
                    core(key + "a", line, la[line], ends[k]["out"][line], None, 0, a_end)
        else:
            lb = line_y_of[k + 1]
            cable((RS_CONT_X + b["in_x"]) / 2, lb["shield"], tag, key + "b")
            dwg.box(safe_id("rs485", key, "from"), f"From {html.escape(a['tag'])}",
                    RS_CONT_X, lb["shield"] + RS_TOFROM_DY, 110, LABEL_H, RS_TEXT + "align=left;" + FONT)
            for line in RS_LINES:
                if ends[k + 1]["in"][line]:
                    core(key + "b", line, lb[line], None, ends[k + 1]["in"][line], RS_CONT_X, 0)

    for r_i, row in enumerate(rows):
        page_row = r_i % RS_ROWS_PER_PAGE
        if page_row == 0:
            part = r_i // RS_ROWS_PER_PAGE + 1
            suffix = f" ({part})" if len(rows) > RS_ROWS_PER_PAGE and part > 1 else ""
            dwg.add_page(net["drawing_name"] + suffix, drawing_name=net["drawing_name"] + suffix)
            pages += 1
            if background:
                dwg.add_background(background)
            for el in note_cells:
                el = deepcopy(el)
                old = el.get("id")
                el.set("id", safe_id("rs485", old))
                c = _cell(el)
                if c is not None and c.get("parent") not in ("0", "1", None):
                    c.set("parent", safe_id("rs485", c.get("parent")))
                dwg.root.append(el)
                dwg.ids.add(el.get("id"))
        top = RS_SINGLE_ROW_Y if single else RS_TOP + page_row * RS_ROW_PITCH
        bottom = top + max(n["h"] for n in row)
        ly = {line: bottom + RS_LINE_DY + k * RS_LINE_PITCH for k, line in enumerate(RS_LINES)}
        for n in row:
            k = flat.index(n)
            line_y_of[k] = ly
            pre = safe_id("rs485", n["tag"])
            has_in, has_out = k > 0, k < len(flat) - 1
            e = {"in": {}, "out": {}}
            if n["kind"] == "ctrl":
                if n["shape"]:
                    pts = place_rs_shape(dwg, n["shape"], pre, n["x"], top, s,
                                         _rs_brand(n, narrow=n["w"] < 150), n.get("fields"))
                    terms = {line: pts[idef["shape_point"]] for line, idef in n["lines"].items()}
                else:
                    labels = {l: idef.get("display_name") or RS_GENERIC_LABEL[l]
                              for l, idef in n["lines"].items()}
                    _, _, terms = place_generic_shape(dwg, pre, n["x"], top, _rs_brand(n), labels)
                land = net["land_earth"] if n.get("land_earth") is None else n["land_earth"]
                for line in RS_LINES:
                    tid, tx, _ = terms.get(line, (None, None, None))
                    stroke = styles[line]
                    # The earth core (cable screen) is carried straight through
                    # each controller and only landed on panel terminals, unless
                    # land_earth. A core with no terminal on a device also
                    # passes straight through.
                    through = tid is None or (line == "shield" and not land)
                    # beside panel-wired terminals only the landed cores go on
                    nb_in = flat[k - 1] if has_in else None
                    nb_out = flat[k + 1] if has_out else None
                    l_in = has_in and not (nb_in["kind"] == "term" and nb_in["panel"]
                                           and not nb_in["terms"][line])
                    l_out = has_out and not (nb_out["kind"] == "term" and nb_out["panel"]
                                             and not nb_out["terms"][line])
                    for side, on, cx in (("in", l_in, n["in_x"]), ("out", l_out, n["out_x"])):
                        if not on:
                            continue
                        cid = f"{pre}_{side}_{line}"
                        dwg.box(cid, "", cx - RS_CIRCLE / 2, ly[line] - RS_CIRCLE / 2,
                                RS_CIRCLE, RS_CIRCLE, RS_CIRCLE_STYLE)
                        e[side][line] = (cid, cx, False)
                        if through:
                            continue
                        if side == "in":
                            dwg.edge(f"{cid}_w", RS_EDGE + stroke + "exitX=1;exitY=0.5;entryX=0.5;entryY=1;",
                                     cid, tid, points=[(tx, ly[line])])
                        else:
                            dwg.edge(f"{cid}_w", RS_EDGE + stroke + "exitX=0.5;exitY=1;entryX=0;entryY=0.5;",
                                     tid, cid, points=[(tx, ly[line])])
                    if through and l_in and l_out:
                        dwg.edge(f"{pre}_{line}_through", RS_EDGE + stroke +
                                 "exitX=1;exitY=0.5;entryX=0;entryY=0.5;",
                                 f"{pre}_in_{line}", f"{pre}_out_{line}")
            else:
                for line in RS_LINES:
                    t = n["terms"][line]
                    if not t:
                        e["in"][line] = e["out"][line] = None
                        continue
                    tid = safe_id("rs485", n["tag"], t)
                    if tid not in dwg.ids:
                        cx = n["tx"][t]
                        cy = bottom - TERM_W / 2
                        dwg.box(tid, t, cx - TERM_W / 2, cy - TERM_H / 2, TERM_W, TERM_H,
                                terminal_style(layout, t) + "rotation=-90;")
                    e["in"][line] = e["out"][line] = (tid, n["tx"][t], True)
            ends[k] = e
        # cables of this row, drawn while its page is the current one
        for n in row:
            k = flat.index(n)
            if k > 0 and row_of[k - 1] != r_i:
                draw_hop(k - 1, "b")
            if k < len(flat) - 1:
                draw_hop(k, "full" if row_of[k + 1] == r_i else "a")
    return pages


# --------------------------------------------------------------------------
# Ethernet layout pages
# --------------------------------------------------------------------------
# One page per ethernet_switches entry: the switch as a box with its display
# name, model and a row per port; each connected port is wired left to the
# name of what plugs into it (a controller tag, or any text such as an uplink).
ETH_BOX_X, ETH_BOX_W = 889, 160     # switch box
ETH_HEAD_H = 44                     # box top -> first port row
ETH_ROW = 20                        # port row pitch
ETH_ROW_H = 31                      # height of one row's labels
ETH_FOOT = 29.5                     # last port row (mid) -> box bottom
ETH_DEV_X = 600                     # device circle (left end of the wire)
ETH_PORT_X = 939                    # port circle inside the box
ETH_CENTRE_Y = 490                  # the box is centred on this, as in the example drawing
ETH_TEXT = "text;html=1;whiteSpace=wrap;strokeColor=none;fillColor=none;verticalAlign=middle;rounded=0;"
ETH_CIRCLE = "ellipse;whiteSpace=wrap;html=1;aspect=fixed;strokeWidth=1;points=[[0.5,0.5,0]];"
ETH_EDGE = ("endArrow=none;html=1;rounded=0;exitX=0.5;exitY=0.5;exitDx=0;exitDy=0;exitPerimeter=0;"
            "entryX=0.5;entryY=0.5;entryDx=0;entryDy=0;entryPerimeter=0;")


def load_ethernet_switches(project: dict) -> list[dict]:
    raw = project.get("ethernet_switches") or {}
    if not isinstance(raw, dict):
        raise ConfigError("ethernet_switches: must be a map of switch tag -> settings")
    out = []
    for tag, cfg in raw.items():
        where = f"ethernet_switches.{tag}"
        if not isinstance(cfg, dict):
            raise ConfigError(f"{where}: must be a map (display_name, model, ports, connections, uplink)")
        n = cfg.get("ports")
        if not isinstance(n, int) or n < 1:
            raise ConfigError(f"{where}.ports: give the number of ports, e.g. ports: 8")
        conns = {}
        for port, dev in (cfg.get("connections") or {}).items():
            if not str(port).isdigit() or not 1 <= int(port) <= n:
                raise ConfigError(f"{where}.connections: port {port!r} is not 1-{n}")
            conns[int(port)] = str(dev)
        up = cfg.get("uplink")
        if up is not None:
            if not isinstance(up, dict) or "port" not in up or "to" not in up:
                raise ConfigError(f"{where}.uplink: write uplink: {{port: 5, to: DF-01}}")
            p = up["port"]
            if not str(p).isdigit() or not 1 <= int(p) <= n:
                raise ConfigError(f"{where}.uplink.port: {p!r} is not 1-{n}")
            if int(p) in conns:
                raise ConfigError(f"{where}: port {p} is both the uplink and connected to {conns[int(p)]}")
            conns[int(p)] = str(up["to"])
        out.append({"tag": str(tag), "ports": n, "conns": conns,
                    "display_name": str(cfg.get("display_name") or tag).strip(),
                    "model": str(cfg.get("model") or "").strip(),
                    "drawing_name": cfg.get("drawing_name") or f"Ethernet Layout - {tag}"})
    return out


def render_ethernet(dwg: Drawing, sw: dict, background: Path | None) -> None:
    dwg.add_page(sw["drawing_name"], drawing_name=sw["drawing_name"])
    if background:
        dwg.add_background(background)
    n = sw["ports"]
    box_h = ETH_HEAD_H + (n - 1) * ETH_ROW + ETH_ROW_H / 2 + ETH_FOOT
    top = max(60.0, ETH_CENTRE_Y - box_h / 2)
    dwg.box("eth_switch", "", ETH_BOX_X, top, ETH_BOX_W, box_h,
            "rounded=0;whiteSpace=wrap;html=1;fillColor=none;")
    dwg.box("eth_switch_name", html.escape(sw["display_name"]), ETH_BOX_X, top + 7, ETH_BOX_W, 18.27,
            ETH_TEXT + "align=center;fontSize=20;fontStyle=1;")
    if sw["model"]:
        dwg.box("eth_switch_model", html.escape(sw["model"]), ETH_BOX_X, top + 28.27, ETH_BOX_W, 18.27,
                ETH_TEXT + "align=center;fontSize=14;fontStyle=1;")
    for p in range(1, n + 1):
        y = top + ETH_HEAD_H + (p - 1) * ETH_ROW          # top of this row's labels
        port = dwg.box(f"eth_port_{p}", "", ETH_PORT_X, y + 12, 6, 6, ETH_CIRCLE)
        dwg.box(f"eth_port_{p}_label", f"Port {p:02d}", ETH_PORT_X, y, 60, ETH_ROW_H,
                ETH_TEXT + "align=center;")
        dev = sw["conns"].get(p)
        if dev is None:
            continue
        end = dwg.box(f"eth_dev_{p}", "", ETH_DEV_X, y + 12, 6, 6, ETH_CIRCLE)
        dwg.box(f"eth_dev_{p}_label", html.escape(dev), ETH_DEV_X - 124, y, 120, ETH_ROW_H,
                ETH_TEXT + "align=right;")
        dwg.edge(f"eth_wire_{p}", ETH_EDGE, end.id, port.id)


# --------------------------------------------------------------------------
# Revision clouds
# --------------------------------------------------------------------------
# `--issue` saves the clean build of the current revision (last row of
# revHistory.csv) as revisions/rev<Rev>.drawio. Every build is compared with
# the snapshot of the revision before the current one; what was added, removed
# or changed is grouped and drawn inside a revision cloud with a triangle
# holding the current revision, on its own "Revision clouds" layer.
# Only the wiring layer is compared (the background/title block is not), and an
# item that has only moved is not clouded: its text, colour or connections must
# change too.
CLOUD_LAYER = "revision_clouds"
CLOUD_COLOUR = "#E51400"
CLOUD_ITEM_PAD = 6       # space around each changed item
CLOUD_MERGE_GAP = 30     # items closer than this share a cloud
CLOUD_PAD = 8            # space between the items and the cloud
CLOUD_SCALLOP = 8        # radius of the cloud's arcs
CLOUD_STYLE_KEYS = ("strokeColor", "fillColor", "fontColor", "dashed", "dashPattern", "shape")


def _style_sig(style: str) -> tuple:
    kv = dict(p.split("=", 1) for p in (style or "").split(";") if "=" in p)
    return tuple((k, kv.get(k)) for k in CLOUD_STYLE_KEYS)


def page_items(diagram) -> dict:
    """Wiring-layer cells of a page: id -> (signature, (x0, y0, x1, y1))."""
    root = diagram.find(".//root")
    if root is None:
        return {}
    elems = {e.get("id"): e for e in root}
    cells = {i: _cell(e) for i, e in elems.items() if _cell(e) is not None}

    def on_wiring(i, depth=0):
        p = cells[i].get("parent")
        if p == "1":
            return True
        return p in cells and depth < 20 and on_wiring(p, depth + 1)

    def abs_box(i, depth=0):
        g = cells[i].find("mxGeometry")
        if g is None or g.get("relative") == "1":
            return None
        x, y = float(g.get("x", 0)), float(g.get("y", 0))
        w, h = float(g.get("width", 0)), float(g.get("height", 0))
        rot = re.search(r"(?:^|;)rotation=(-?[0-9.]+)", cells[i].get("style") or "")
        if rot and round(float(rot.group(1))) % 180 == 90:   # quarter turn: swap about the centre
            cx, cy = x + w / 2, y + h / 2
            w, h = h, w
            x, y = cx - w / 2, cy - h / 2
        p = cells[i].get("parent")
        if p in cells and p != "1" and depth < 20:
            pb = abs_box(p, depth + 1)
            if pb:
                x, y = x + pb[0], y + pb[1]
        return (x, y, x + w, y + h)

    out = {}
    for i, c in cells.items():
        if i in ("0", "1") or not on_wiring(i):
            continue
        label = _plain(_label(elems[i]))
        if c.get("edge") == "1":
            pts = [(float(p.get("x", 0)), float(p.get("y", 0))) for p in c.iter("mxPoint")]
            for end in (c.get("source"), c.get("target")):
                b = abs_box(end) if end in cells else None
                if b:
                    pts.append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
            if not pts:
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            box = (min(xs), min(ys), max(xs), max(ys))
            sig = ("edge", label, _style_sig(c.get("style")), c.get("source"), c.get("target"))
        else:
            box = abs_box(i)
            if box is None:
                continue
            sig = ("cell", label, _style_sig(c.get("style")))
        out[i] = (sig, box)
    return out


def changed_boxes(old_diagram, new_diagram) -> list[tuple]:
    old = page_items(old_diagram) if old_diagram is not None else {}
    new = page_items(new_diagram)
    boxes = [box for i, (sig, box) in new.items() if i not in old or old[i][0] != sig]
    # A removed item is clouded where it used to be, but only if something is
    # drawn there now: a cloud round empty space (e.g. after the layout moved)
    # says nothing, and whatever replaced the item is clouded where it now is.
    def drawn_at(b):
        p = CLOUD_ITEM_PAD
        return any(b[0] - p <= n[2] and n[0] <= b[2] + p and b[1] - p <= n[3] and n[1] <= b[3] + p
                   for n in (nb for _, nb in new.values()))
    boxes += [box for i, (sig, box) in old.items() if i not in new and drawn_at(box)]
    return boxes


def cluster_boxes(boxes: list[tuple]) -> list[tuple]:
    """Merge boxes that overlap or sit within CLOUD_MERGE_GAP of each other."""
    groups = [(b[0] - CLOUD_ITEM_PAD, b[1] - CLOUD_ITEM_PAD,
               b[2] + CLOUD_ITEM_PAD, b[3] + CLOUD_ITEM_PAD) for b in boxes]
    merged = True
    while merged:
        merged = False
        out = []
        for b in groups:
            for k, o in enumerate(out):
                if (b[0] <= o[2] + CLOUD_MERGE_GAP and o[0] <= b[2] + CLOUD_MERGE_GAP
                        and b[1] <= o[3] + CLOUD_MERGE_GAP and o[1] <= b[3] + CLOUD_MERGE_GAP):
                    out[k] = (min(b[0], o[0]), min(b[1], o[1]), max(b[2], o[2]), max(b[3], o[3]))
                    merged = True
                    break
            else:
                out.append(b)
        groups = out
    return groups


def cloud_svg(w: float, h: float) -> str:
    """A scalloped (revision cloud) outline as an SVG data URI for draw.io."""
    import base64
    r = CLOUD_SCALLOP
    m = r + 2                                    # room for the arcs outside the box
    W, H = w + 2 * m, h + 2 * m

    def side(x0, y0, x1, y1):
        n = max(1, round(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / (2 * r)))
        seg = []
        for k in range(1, n + 1):
            x, y = x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n
            rr = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / n / 2
            seg.append(f"A{rr:.2f} {rr:.2f} 0 0 1 {x:.2f} {y:.2f}")
        return " ".join(seg)
    x0, y0, x1, y1 = m, m, m + w, m + h
    d = (f"M{x0} {y0} " + side(x0, y0, x1, y0) + " " + side(x1, y0, x1, y1) + " "
         + side(x1, y1, x0, y1) + " " + side(x0, y1, x0, y0) + " Z")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" '
           f'viewBox="0 0 {W:.2f} {H:.2f}"><path d="{d}" fill="none" stroke="{CLOUD_COLOUR}" '
           f'stroke-width="1.5"/></svg>')
    return "data:image/svg+xml," + base64.b64encode(svg.encode()).decode()


def add_revision_clouds(new_file: ET.Element, old_file: ET.Element, rev: str) -> tuple[int, int]:
    """Draw clouds on every page of new_file where it differs from old_file.
    Returns (clouds, pages)."""
    old_list = list(old_file.iter("diagram"))
    new_list = list(new_file.iter("diagram"))
    old_by_name = {d.get("name"): d for d in old_list}
    # A page whose name is new (e.g. a renamed RS485 network) is compared with an
    # old page of the same kind (text before " - ") that no new page took.
    taken = {d.get("name") for d in new_list if d.get("name") in old_by_name}
    spare = [d for d in old_list if d.get("name") not in taken]
    kind = lambda d: (d.get("name") or "").split(" - ")[0]
    match = {}
    for d in new_list:
        if d.get("name") in old_by_name:
            match[id(d)] = old_by_name[d.get("name")]
        else:
            o = next((o for o in spare if kind(o) == kind(d)), None)
            if o is not None:
                spare.remove(o)
            match[id(d)] = o
    n_clouds = n_pages = 0
    for d in new_list:
        model = d.find("mxGraphModel")
        page_w = float(model.get("pageWidth", 1654)) if model is not None else 1654
        page_h = float(model.get("pageHeight", 1169)) if model is not None else 1169
        groups = cluster_boxes(changed_boxes(match[id(d)], d))
        # keep every cloud (with its scallops and triangle) inside the page border
        edge = CLOUD_SCALLOP + 12
        groups = [(max(b[0], edge), max(b[1], edge + 20), min(b[2], page_w - edge - 20),
                   min(b[3], page_h - edge)) for b in groups]
        groups = [b for b in groups if b[2] > b[0] and b[3] > b[1]]
        if not groups:
            continue
        n_pages += 1
        root = d.find(".//root")
        ET.SubElement(root, "mxCell", {"id": CLOUD_LAYER, "value": "Revision clouds", "parent": "0"})
        for k, (x0, y0, x1, y1) in enumerate(groups, start=1):
            x0, y0, x1, y1 = x0 - CLOUD_PAD, y0 - CLOUD_PAD, x1 + CLOUD_PAD, y1 + CLOUD_PAD
            w, h = x1 - x0, y1 - y0
            m = CLOUD_SCALLOP + 2
            cell = ET.SubElement(root, "mxCell", {
                "id": f"rev_cloud_{k}", "parent": CLOUD_LAYER, "vertex": "1", "value": "",
                "style": f"shape=image;imageAspect=0;aspect=fixed;verticalLabelPosition=bottom;"
                         f"html=1;image={cloud_svg(w, h)};"})
            ET.SubElement(cell, "mxGeometry", {"x": num(round(x0 - m, 2)), "y": num(round(y0 - m, 2)),
                                               "width": num(round(w + 2 * m, 2)),
                                               "height": num(round(h + 2 * m, 2)), "as": "geometry"})
            tri = ET.SubElement(root, "mxCell", {
                "id": f"rev_cloud_{k}_rev", "parent": CLOUD_LAYER, "vertex": "1",
                "value": html.escape(str(rev)),
                "style": f"triangle;direction=north;whiteSpace=wrap;html=1;fillColor=#FFFFFF;"
                         f"strokeColor={CLOUD_COLOUR};fontColor={CLOUD_COLOUR};fontStyle=1;fontSize=9;"
                         "verticalAlign=bottom;spacingBottom=1;"})
            ET.SubElement(tri, "mxGeometry", {"x": num(round(x1 + m - 8, 2)), "y": num(round(y0 - m - 18, 2)),
                                              "width": "22", "height": "20", "as": "geometry"})
            n_clouds += 1
    return n_clouds, n_pages


def revision_baseline(revisions: list, rev_dir: Path) -> tuple[str | None, Path | None]:
    """(current rev, snapshot of the latest earlier rev that was issued)."""
    if not revisions:
        return None, None
    current = revisions[-1]["Rev"]
    for r in reversed(revisions[:-1]):
        snap = rev_dir / f"rev{r['Rev']}.drawio"
        if snap.is_file():
            return current, snap
    return current, None


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("points", type=Path, help="project points.yml")
    ap.add_argument("-o", "--output", type=Path, default=Path("output.drawio"))
    ap.add_argument("--controller-library", type=Path, action="append", default=[],
                    help="extra folder to search for controller template YAML (repeatable)")
    ap.add_argument("--device-library", type=Path, action="append", default=[],
                    help="extra folder to search for device template YAML (repeatable)")
    ap.add_argument("--relay-library", type=Path, action="append", default=[],
                    help="extra folder to search for relay type YAML (repeatable)")
    ap.add_argument("--ignore-terminal-order", action="store_true",
                    help="warn instead of failing when a route's terminals are out of order")
    ap.add_argument("--background", type=Path,
                    help="background .drawio (title block/border). Default: "
                         "layout.background in points.yml, else backgroundTemplates/Background.drawio")
    ap.add_argument("--no-background", action="store_true", help="draw without a background")
    ap.add_argument("--project-details", type=Path,
                    help="title block values. Default: projectDetails.yml next to points.yml")
    ap.add_argument("--rev-history", type=Path,
                    help="revision history CSV. Default: revHistory.csv next to points.yml")
    ap.add_argument("--cables", type=Path,
                    help="project cable list. Default: cables.yml next to points.yml")
    ap.add_argument("--cable-library", type=Path, action="append", default=[],
                    help="extra folder to search for cable type YAML (repeatable)")
    ap.add_argument("--no-terminal-strips", action="store_true",
                    help="only draw the points page, no terminal strip pages")
    ap.add_argument("--no-relays", action="store_true",
                    help="leave out the Relays page")
    ap.add_argument("--no-breakers", action="store_true",
                    help="leave out the Breakers page")
    ap.add_argument("--no-rs485", action="store_true",
                    help="leave out the RS485 layout pages (rs485_networks)")
    ap.add_argument("--no-ethernet", action="store_true",
                    help="leave out the Ethernet layout pages (ethernet_switches)")
    ap.add_argument("--issue", action="store_true",
                    help="no longer needed: every build saves the snapshot of the current revision")
    ap.add_argument("--no-snapshot", action="store_true",
                    help="trial build: do not update the current revision's snapshot")
    ap.add_argument("--no-revision-clouds", action="store_true",
                    help="do not compare with the last issued revision or draw clouds")
    ap.add_argument("--revisions-dir", type=Path,
                    help="where revision snapshots are kept. Default: revisions/ next to points.yml")
    a = ap.parse_args()

    project = load_yaml(a.points)
    if project.get("schema_version") != 4:
        raise ConfigError(f"schema_version must be 4, got {project.get('schema_version')!r}")
    points = project.get("points")
    if not isinstance(points, dict) or not points:
        raise ConfigError("points: must contain at least one point")
    controllers = project.get("controllers") or {}
    if not controllers:
        raise ConfigError("controllers: must list at least one controller")

    here = Path(__file__).resolve().parent
    search = a.controller_library + [a.points.parent, here / "controllerTemplates", here]
    ctrl_points, ctrl_tpl = {}, {}
    for name, cfg in controllers.items():
        path = find_controller_template(cfg.get("template", ""), search)
        ctrl_points[name] = load_controller_points(path)
        ctrl_tpl[name] = (path, load_yaml(path))

    # Devices that are not controllers (VSDs, meters...): defined once at the
    # top level, placed on RS485 networks by listing their tag in order:.
    devices = project.get("devices") or {}
    if not isinstance(devices, dict):
        raise ConfigError("devices: must be a map of device tag -> settings")
    dev_search = a.device_library + [a.points.parent / "deviceTemplates", here / "deviceTemplates"]
    dev_tpl = {}
    for name, cfg in devices.items():
        if name in controllers:
            raise ConfigError(f"devices.{name}: {name} is already a controller tag")
        if not isinstance(cfg, dict) or not cfg.get("template"):
            raise ConfigError(f"devices.{name}: needs template: (a file in deviceTemplates/)")
        path = find_controller_template(cfg["template"], dev_search, kind="device")
        dev_tpl[name] = (path, load_yaml(path))

    layout_cfg = project.get("layout") or {}
    layout = Layout.from_yaml(layout_cfg)
    # Relays: panel relays wired with {relay: R1, pin: A1} route ends.
    layout.relays = load_relays(
        project, a.relay_library + [a.points.parent / "relayTemplates", here / "relayTemplates"],
        [a.points.parent, here / "drawioTemplates" / "libraries"], layout,
        set(map(str, controllers)) | set(map(str, devices)))
    layout.breakers = load_breakers(project, layout,
                                    set(map(str, controllers)) | set(map(str, devices)) | set(layout.relays))
    PIN_KINDS.clear()
    PIN_KINDS.update({t: "relay" for t in layout.relays})
    PIN_KINDS.update({t: "breaker" for t in layout.breakers})
    resolve_relay_ends(points, layout.relays, layout.breakers)
    normalise_direction(points, layout)
    cable_types = load_cable_types(a.cable_library + [a.points.parent / "cableTypes", here / "cableTypes"])
    cables = {}
    cables_file = a.cables or a.points.parent / "cables.yml"
    if cables_file.is_file():
        cables = load_cables(cables_file, cable_types)
    elif a.cables:
        raise ConfigError(f"cables file not found: {cables_file}")
    rs_cable_tags = {str(n["cable"]) for n in (project.get("rs485_networks") or {}).values()
                     if isinstance(n, dict) and n.get("cable") is not None}
    validate(points, controllers, ctrl_points, layout, a.ignore_terminal_order, cables, cable_types,
             rs_cable_tags)
    rs_cfg = layout_cfg.get("rs485") or {}
    rs_nets = [] if a.no_rs485 else load_rs485_networks(
        project, controllers, ctrl_tpl,
        [a.points.parent, here / "drawioTemplates" / "libraries"], cables, cable_types,
        devices, dev_tpl)
    switches = [] if a.no_ethernet else load_ethernet_switches(project)
    rs_note = None
    if rs_nets and rs_cfg.get("note", True) is not False:
        rs_note = here / str(rs_cfg.get("note") or "drawioTemplates/notes/RS485_Note.drawio")
        if not rs_note.is_file():
            raise ConfigError(f"layout.rs485.note: file not found: {rs_note}")
    wired = {split_relay_pin(t)[0] for p in points.values() for r in (p.get("wiring") or {}).values()
             for t in route_terminals(r) if is_relay_pin(t)}
    for tag in layout.relays:
        if tag not in wired:
            print(f"WARNING: relay {tag} is under relays: but no wire uses it", file=sys.stderr)
    for msg in dict.fromkeys(wire_number_problems(points, ctrl_points)):
        print("WARNING: " + msg, file=sys.stderr)

    background = None
    if not a.no_background:
        if a.background:
            background = a.background
        elif layout_cfg.get("background"):
            background = here / layout_cfg["background"]
        elif (here / "backgroundTemplates" / "Background.drawio").is_file():
            background = here / "backgroundTemplates" / "Background.drawio"
        if background and not background.is_file():
            raise ConfigError(f"background file not found: {background}")

    title_fields = {}
    details = a.project_details or a.points.parent / "projectDetails.yml"
    if details.is_file():
        raw = load_yaml(details)
        # Keys may sit under a top-level "Project:" section or at the top level.
        section = raw.get("Project") if isinstance(raw.get("Project"), dict) else raw
        title_fields = {str(k): v for k, v in section.items() if not isinstance(v, (dict, list))}
    elif a.project_details:
        raise ConfigError(f"project details file not found: {details}")

    revisions = []
    rev_file = a.rev_history or a.points.parent / "revHistory.csv"
    if rev_file.is_file():
        revisions = load_revisions(rev_file)
    elif a.rev_history:
        raise ConfigError(f"revision history file not found: {rev_file}")

    dwg = render(points, controllers, ctrl_points, layout, background, title_fields, revisions)
    point_segs = wire_segments(points, ctrl_points, layout)
    brk_segs = breaker_segments(layout)
    strip_pages = 0
    if not a.no_terminal_strips:
        strip_pages = render_strips(dwg, point_segs + brk_segs + rs485_segments(rs_nets, layout),
                                    layout, background)
    breaker_pages = 0 if a.no_breakers else render_breakers(
        dwg, layout.breakers, point_segs + brk_segs, layout, background,
        layout_cfg.get("breaker_groups"))
    relay_pages = 0 if a.no_relays else render_relays(
        dwg, layout.relays, point_segs + brk_segs, layout, background)
    rs_pages = sum(render_rs485(dwg, net, layout, background, rs_note,
                                float(rs_cfg.get("scale", RS_SCALE))) for net in rs_nets)
    for sw in switches:
        render_ethernet(dwg, sw, background)
    rev_dir = a.revisions_dir or a.points.parent / "revisions"
    current_rev, baseline = revision_baseline(revisions, rev_dir)
    # Every build saves its clean output (no clouds) as the snapshot of the
    # revision on the last line of revHistory.csv. Adding the next line to the
    # CSV freezes it: from then on builds save the new revision's snapshot and
    # are clouded against this one. Earlier revisions' snapshots are never touched.
    snap = rev_dir / f"rev{current_rev}.drawio" if current_rev else None
    if a.issue:
        print("NOTE: --issue is no longer needed; every build saves the current revision's snapshot",
              file=sys.stderr)
    if snap and not a.no_snapshot:
        rev_dir.mkdir(parents=True, exist_ok=True)
        dwg.save(snap)
    if baseline is not None and len(revisions) > 1 and baseline.stem[3:] != str(revisions[-2]["Rev"]):
        print(f"NOTE: rev {revisions[-2]['Rev']} has no snapshot, so rev {current_rev} is compared "
              f"with rev {baseline.stem[3:]}", file=sys.stderr)
    cloud_msg = ""
    if not a.no_revision_clouds and current_rev:
        if baseline is None:
            cloud_msg = f", no revision clouds (no earlier issued revision in {rev_dir})"
        else:
            n_clouds, n_pages = add_revision_clouds(dwg.mxfile, ET.parse(baseline).getroot(), current_rev)
            prev = baseline.stem[3:]
            cloud_msg = f", {n_clouds} revision cloud(s) on {n_pages} page(s) (rev {current_rev} vs {prev})"
    dwg.save(a.output)

    n_routes = sum(len(p.get("wiring") or {}) for p in points.values())
    print(f"Drew {len(points)} point(s), {n_routes} connection(s), "
          f"{strip_pages} terminal strip page(s), {breaker_pages} breaker page(s), "
          f"{relay_pages} relay page(s), {rs_pages} RS485 page(s), "
          f"{len(switches)} Ethernet page(s) -> {a.output}"
          + (f" (background: {background.name})" if background else "") + cloud_msg)
    if snap and not a.no_snapshot:
        print(f"Snapshot of rev {current_rev} saved to {snap}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)
