"""Build draw.io custom shape libraries for controllers.

Each device is described in DEVICES below as top/bottom rows of terminal blocks.
Writes, per device, <key>_library.xml (File > Open Library) and <key>.drawio
(a page holding the same shape), plus JCI_Controllers_library.xml with all JCI
devices in one library.

    python3 build_libraries.py [out_dir]
"""
import base64
import json
import os
import sys
import zlib
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

P = 24          # terminal pitch
NUM_H = 16      # terminal number box
LBL_H = 70      # terminal label
HDR_H = 16      # block header
FUNC_H = 90     # editable function label
BRAND_H = 60
BLOCK_GAP = 16
MARGIN = 20


def T(num, label, func="", point=None, span=1):
    """One terminal. span > 1 makes it that many pitches wide (e.g. an RJ45 port)."""
    return {"num": num, "label": label, "func": func, "point": point or label, "span": span}


def block(header, terms, gap_before=0, all_tiers=False, right=False):
    """right=True pins the block to the right-hand end of its row."""
    return {"header": header, "terms": terms, "gap": gap_before, "all_tiers": all_tiers, "right": right}


def block_width(b):
    return sum(t["span"] for t in b["terms"]) * P


# ---------------------------------------------------------------- devices --
def jci_bo(n_from, count):
    out, num = [], n_from
    for i in range(1, count + 1):
        out += [T(f"{num:02d}", f"BO-{i}"), T(f"{num + 1:02d}", f"BO-C{i}")]
        num += 2
    return out


def jci_co(n_from, count):
    out, num = [], n_from
    for i in range(1, count + 1):
        out += [T(f"{num:02d}", f"CO-{i}"), T(f"{num + 1:02d}", f"CO-C{i}")]
        num += 2
    return out


POWER = block("24V~", [T("01", "COM", "24VAC common", "24V_COM"),
                       T("02", "HOT", "24VAC hot", "24V_HOT")])
FC_BUS = block("FC BUS", [T("01", "SHD", "", "FC_SHD"), T("02", "COM", "", "FC_COM"),
                          T("03", "-", "", "FC-"), T("04", "+", "", "FC+")], 24)
SA_BUS = block("SA BUS", [T("01", "PWR", "", "SA_PWR"), T("02", "COM", "", "SA_COM"),
                          T("03", "-", "", "SA-"), T("04", "+", "", "SA+")])

CG_TOP = [
    block("BINARY", jci_bo(1, 3)),
    block("CONFIGURABLE", jci_co(7, 4)),
    block("ANALOG", [T("15", "AO-1"), T("16", "AO-C1/C2"), T("17", "AO-2")], 24),
    block(None, [], 0),
]
CG_BOTTOM_IO = [
    block("UNIVERSAL", [T("01", "UI-1"), T("02", "UI-C1/C2"), T("03", "UI-2"), T("04", "UI-3"),
                        T("05", "UI-C3/C4"), T("06", "UI-4"), T("07", "+15V", "", "+15V_1")]),
    block("UNIVERSAL", [T("08", "+15V", "", "+15V_2"), T("09", "UI-5"), T("10", "UI-C5/C6"),
                        T("11", "UI-6"), T("12", "UI-7"), T("13", "UI-C7")]),
    block("BINARY", [T("14", "BI-1"), T("15", "BI-C1/C2"), T("16", "BI-2")]),
]

SNC_TOP = [
    block("BINARY", jci_bo(1, 7)),
    block("CONFIGURABLE", [T("15", "CO-1"), T("16", "CO-C1"), T("17", "CO-2"), T("18", "CO-C2"),
                           T("19", "COM", "24VAC common", "CO_COM_1_2"),
                           T("20", "24V", "24VAC hot", "CO_24V_1_2")]),
    block("CONFIGURABLE", [T("21", "CO-3"), T("22", "CO-C3"), T("23", "CO-4"), T("24", "CO-C4"),
                           T("25", "COM", "24VAC common", "CO_COM_3_4"),
                           T("26", "24V", "24VAC hot", "CO_24V_3_4")]),
    block("ANALOG", [T("27", "AO-1"), T("28", "AO-C1/C2"), T("29", "AO-2"),
                     T("30", "AO-3"), T("31", "AO-C3/C4"), T("32", "AO-4")]),
]
# RJ45 port at the lower left of the SNC, beside the input terminals; present on both tier shapes
SNC_ETHERNET = block("ETHERNET", [T("ETH", "RJ45", "Ethernet (BACnet/IP)", "ETH", span=2)], all_tiers=True)

SNC_BOTTOM = [
    SNC_ETHERNET,
    block("UNIVERSAL (upper tier)", [T("01", "UI-1"), T("02", "UI-C1/C2"), T("03", "UI-2"),
                                     T("04", "UI-3"), T("05", "UI-C3/C4"), T("06", "UI-4")]),
    block("UNIVERSAL (upper tier)", [T("07", "UI-5"), T("08", "UI-C5/C6"), T("09", "UI-6"),
                                     T("10", "UI-7"), T("11", "UI-C7"), T("12", "+15V", "", "+15V_1")]),
    block("BINARY (upper tier)", [T("13", "BI-1"), T("14", "BI-C1/C2"), T("15", "BI-2"),
                                  T("16", "BI-3"), T("17", "BI-C3/C4"), T("18", "BI-4"),
                                  T("19", "BI-5"), T("20", "BI-C5/C6"), T("21", "BI-6")]),
    block("UNIVERSAL (lower tier)", [T("22", "UI-8"), T("23", "UI-C8/C9"), T("24", "UI-9"),
                                     T("25", "UI-10"), T("26", "UI-C10/C11"), T("27", "UI-11")], 8),
    block("UNIVERSAL (lower tier)", [T("28", "UI-12"), T("29", "UI-C12/C13"), T("30", "UI-13"),
                                     T("31", "UI-14"), T("32", "UI-C14"), T("33", "+15V", "", "+15V_2")]),
    block("BINARY (lower tier)", [T("34", "BI-7"), T("35", "BI-C7/C8"), T("36", "BI-8"),
                                  T("37", "BI-9"), T("38", "BI-C9/C10"), T("39", "BI-10"),
                                  T("40", "BI-11"), T("41", "BI-C11")]),
    FC_BUS,
    SA_BUS,
]

HT_TOP = [
    block("A2 / A3 OUT", [T(None, "A2 +", "4-20mA Out A2 +", "A2+"), T(None, "A2 -", "4-20mA Out A2 -", "A2-"),
                          T(None, "A3 +", "4-20mA Out A3 +", "A3+"), T(None, "A3 -", "4-20mA Out A3 -", "A3-")]),
    block("RELAYS", [T(None, "COM", "Relay common C0-C4", "COM_C0_C4"), T(None, "C0", "Pump 3 Run"),
                     T(None, "C1", "Pump 3 Fault"), T(None, "C2", "Pump 4 Run"),
                     T(None, "C3", "Pump 4 Fault"), T(None, "C4", "Rain / Mains")], 24),
    block("RELAYS", [T(None, "COM", "Relay common C5-C9", "COM_C5_C9"), T(None, "C5", "General Fault"),
                     T(None, "C6", "Pump 1 Run"), T(None, "C7", "Pump 1 Fault"),
                     T(None, "C8", "Pump 2 Run"), T(None, "C9", "Pump 2 Fault")]),
    block("POWER", [T(None, "PWR +", "24Vdc Power +", "PWR+"), T(None, "PWR -", "24Vdc Power -", "PWR-")], 100),
]


def rs485(name):
    return block(f"{name} RS485", [T(None, "D+", "", f"{name}_D+"), T(None, "D-", "", f"{name}_D-"),
                                   T(None, "GND", "", f"{name}_GND")])


HT_BOTTOM = [
    block("AN. IN", [T(None, "A0 IN", "4-20mA In A0", "A0"), T(None, "A1 IN", "4-20mA In A1", "A1")]),
    block("INPUTS", [T(None, "+24V", "+24Vdc for inputs"), T(None, "B0+", "Low Level Alarm", "B0"),
                     T(None, "B1+", "High Pressure", "B1"), T(None, "B2+", "Unused", "B2")], 24),
    block("INPUTS", [T(None, "B3+", "Unused", "B3"), T(None, "B4+", "Unused", "B4"),
                     T(None, "B5+", "Flow Meter / Switch", "B5"), T(None, "COM", "Input common", "COM_B")]),
    rs485("DRIVES") | {"gap": 40}, rs485("HMI"), rs485("SCADA"),
]

# ---- Metasys IOM series: terminals carry their names only (no numbers on the housing)
def iom_relay(n):
    return block(f"RELAY {n}", [T(None, f"OUT{n} NO", "", f"OUT{n}_NO"), T(None, f"OCOM{n}"),
                                T(None, f"OUT{n} NC", "", f"OUT{n}_NC")])


def iom_pairs(prefix, com, nums):
    out = []
    for n in nums:
        out += [T(None, f"{prefix}{n}"), T(None, f"{com}{n}")]
    return out


IOM_POWER = block("24V~", [T(None, "COM", "24VAC common", "24V_COM"),
                           T(None, "HOT", "24VAC hot", "24V_HOT")], right=True)
IOM_BUS = block("SA / FC BUS", [T(None, "+", "", "BUS+"), T(None, "-", "", "BUS-"),
                                T(None, "COM", "", "BUS_COM"),
                                T(None, "SHLD/PWR", "FC shield / SA PWR", "BUS_SHLD_PWR")], right=True)


def iom(model, desc, counts, top, bottom):
    return {"title": f"JCI {model} {desc}", "jci": True, "numbered": False,
            "brand": ("#F5F5F0", "#333333", "Metasys", f"{model}  ·  {desc}", counts),
            "top": top + [IOM_POWER], "bottom": bottom + [IOM_BUS]}


IOMS = {
    "JCI_IOM1711": iom("IOM1711", "Input/Output Module", "4 BI", [], [
        block("BINARY", iom_pairs("IN", "ICOM", range(1, 5)))]),
    "JCI_IOM2711": iom("IOM2711", "Input/Output Module", "2 UI · 2 UO · 2 BO (relay)",
        [iom_relay(1), iom_relay(2), block("UNIVERSAL", iom_pairs("OUT", "OCOM", (3, 4)), 24)], [
        block("UNIVERSAL", [T(None, "+15V"), T(None, "IN1"), T(None, "ICOM1"), T(None, "IN2"), T(None, "ICOM2")])]),
    "JCI_IOM3711": iom("IOM3711", "Input/Output Module", "4 UI · 4 UO · 4 BO (relay)",
        [iom_relay(n) for n in range(1, 5)] + [block("UNIVERSAL", iom_pairs("OUT", "OCOM", range(5, 9)), 24)], [
        block("UNIVERSAL", [T(None, "+15V", "", "+15V_1"), T(None, "IN1"), T(None, "ICOM1"), T(None, "IN2")]),
        block("UNIVERSAL", [T(None, "ICOM2"), T(None, "+15V", "", "+15V_2"), T(None, "IN3"), T(None, "ICOM3")]),
        block("UNIVERSAL", [T(None, "IN4"), T(None, "ICOM4")])]),
    "JCI_IOM4711": iom("IOM4711", "Input/Output Module", "6 UI · 2 BI · 4 CO · 2 AO · 3 BO",
        [block("BINARY", iom_pairs("OUT", "OCOM", (1, 2, 3))),
         block("CONFIGURABLE", iom_pairs("OUT", "OCOM", (4, 5, 6, 7)), 24),
         block("ANALOG", iom_pairs("OUT", "OCOM", (8, 9)))], [
        block("UNIVERSAL", [T(None, "+15V", "", "+15V_1"), T(None, "IN1"), T(None, "ICOM1"), T(None, "IN2")]),
        block("UNIVERSAL", [T(None, "ICOM2"), T(None, "+15V", "", "+15V_2"), T(None, "IN3"), T(None, "ICOM3")]),
        block("UNIVERSAL", [T(None, "IN4"), T(None, "ICOM4"), T(None, "+15V", "", "+15V_3"), T(None, "IN5")]),
        block("UNIVERSAL", [T(None, "ICOM5"), T(None, "IN6"), T(None, "ICOM6")]),
        block("BINARY", iom_pairs("IN", "ICOM", (7, 8)))]),
}

DEVICES = {
    "HydroTouch_COM-30085": {
        "title": "HydroTouch FPC COM-30085",
        "brand": ("#D35A27", "#FFFFFF", "HydroTOUCH", "MULTIPUMP CONTROLLER",
                  "FPC-SERIES&nbsp;&nbsp;COM-30085<br>&#9675; POWER/STATUS&nbsp;&nbsp;&#9675; FAULT"),
        "top": HT_TOP, "bottom": HT_BOTTOM, "jci": False,
    },
    "JCI_CGM09090": {
        "title": "JCI CGM09090 General Purpose Controller",
        "brand": ("#F5F5F0", "#333333", "Metasys", "CGM09090  ·  General Purpose Application Controller",
                  "7 UI · 2 BI · 4 CO · 2 AO · 3 BO"),
        "top": CG_TOP[:3] + [block("24V~", POWER["terms"], 140)],
        "bottom": CG_BOTTOM_IO + [FC_BUS, SA_BUS], "jci": True,
    },
    "JCI_XPM09090": {
        "title": "JCI XPM09090 Expansion Module",
        "brand": ("#F5F5F0", "#333333", "Metasys", "XPM09090  ·  I/O Expansion Module",
                  "7 UI · 2 BI · 4 CO · 2 AO · 3 BO"),
        "top": CG_TOP[:3] + [block("24V~", POWER["terms"], 140)],
        "bottom": CG_BOTTOM_IO + [block("SA / FC BUS", [
            T("01", "SHD/PWR", "FC shield / SA 15VDC", "BUS_SHD_PWR"), T("02", "COM", "", "BUS_COM"),
            T("03", "-", "", "BUS-"), T("04", "+", "", "BUS+")], 24)], "jci": True,
    },
    "JCI_SNC25152": {
        "title": "JCI SNC25152 Supervisory Network Controller",
        "brand": ("#F5F5F0", "#333333", "Metasys", "SNC25152  ·  Supervisory Network Controller",
                  "14 UI · 11 BI · 4 CO · 4 AO · 7 BO"),
        "top": SNC_TOP + [block("24V~", POWER["terms"], 140)],
        "bottom": SNC_BOTTOM, "jci": True,
    },
}
DEVICES.update(IOMS)

# ---- SNC1612x: outputs read from the F4-SNC guide photo. The input terminal numbers are not
# legible in any published figure; they are inferred from the SNC2515x numbering (verify on a unit).
SNC16_TOP = [
    block("BINARY", jci_bo(1, 4)),
    block("CONFIGURABLE", [T("09", "CO-1"), T("10", "CO-C1"), T("11", "CO-2"), T("12", "CO-C2"),
                           T("13", "COM", "24VAC common", "CO_COM_1_2"),
                           T("14", "24V", "24VAC hot", "CO_24V_1_2")], 56),
    block("CONFIGURABLE", [T("15", "CO-3"), T("16", "CO-C3"), T("17", "CO-4"), T("18", "CO-C4"),
                           T("19", "COM", "24VAC common", "CO_COM_3_4"),
                           T("20", "24V", "24VAC hot", "CO_24V_3_4")]),
    block("ANALOG", [T("21", "AO-1"), T("22", "AO-C1/C2"), T("23", "AO-2"),
                     T("24", "AO-3"), T("25", "AO-C3/C4"), T("26", "AO-4")]),
    block("24V~", POWER["terms"], right=True),
]
SNC16_BOTTOM = SNC_BOTTOM[:4] + [
    block("UNIVERSAL (lower tier)", [T("22", "UI-8"), T("23", "UI-C8/C9"), T("24", "UI-9"),
                                     T("25", "UI-10"), T("26", "UI-C10"), T("27", "+15V", "", "+15V_2")], 8),
    FC_BUS, SA_BUS,
]


# ---- SNE network engines: no onboard I/O; power, Ethernet, USB and FC bus only.
def sne_fc(n):
    return block(f"FC BUS-{n}", [T(None, "+", "", f"FC{n}+"), T(None, "-", "", f"FC{n}-"),
                                 T(None, "COM", "", f"FC{n}_COM"), T(None, "SHD", "", f"FC{n}_SHD")])


def sne(model, models, fc_count):
    bottom = [block("ETHERNET", [T(None, "RJ45", "Ethernet (BACnet/IP)", "ETH", span=2)]),
              block("USB", [T(None, "USB-1", "", "USB-1", span=2), T(None, "USB-2", "", "USB-2", span=2)])]
    bottom += [sne_fc(n) for n in range(fc_count, 0, -1)]
    bottom[2] = dict(bottom[2], gap=24)
    bottom += [block("FC BUS", [T(None, "RJ12", "FC Bus port (MAP)", "FC_PORT", span=2)])]
    return {"title": f"JCI {model} Supervisory Network Engine", "jci": True, "numbered": False,
            "min_width": 600,  # same housing for every SNE; room for the name strip text
            "brand": ("#F5F5F0", "#333333", "Metasys", f"{models}  ·  Supervisory Network Engine",
                      f"No onboard I/O · {fc_count} FC Bus"),
            "top": [block("24 VDC  /  24V~", [T(None, "24VDC", "24 VDC barrel jack", "24VDC_JACK", span=2),
                                             T(None, "COM", "24VAC common", "24V_COM"),
                                             T(None, "HOT", "24VAC hot", "24V_HOT")], right=True)],
            "bottom": bottom}


EXTRA = {
    "JCI_SNC16122": {
        "title": "JCI SNC16122 Supervisory Network Controller",
        "brand": ("#F5F5F0", "#333333", "Metasys", "SNC16122  ·  Supervisory Network Controller",
                  "10 UI · 6 BI · 4 CO · 4 AO · 4 BO"),
        "top": SNC16_TOP, "bottom": SNC16_BOTTOM, "jci": True,
    },
    "JCI_SNE2200x": sne("SNE2200x", "SNE2200x", 2),
    "JCI_SNE1100x": sne("SNE1100x", "SNE1100x / SNE1050x / SNE110Lx", 1),
}
DEVICES.update(EXTRA)

# ----------------------------------------------------------------- builder --
TERM_FILL = {True: ("#3C3C3C", "#000000", "#FFFFFF"), False: ("#9CCC65", "#33691E", "#000000")}


def build(dev):
    cells, nid = [], [0]
    jci = dev["jci"]
    has_num = dev.get("numbered", jci)

    def add(x, y, w, h, style, value="", attrs=None, connectable=False):
        nid[0] += 1
        cid = f"t{nid[0]}"
        geo = f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/>'
        conn = "" if connectable else ' connectable="0"'
        if attrs:
            a = " ".join(f"{k}={quoteattr(str(v))}" for k, v in attrs.items())
            cells.append(f'<object label={quoteattr(value)} {a} id="{cid}"><mxCell style={quoteattr(style)} '
                         f'vertex="1"{conn} parent="grp">{geo}</mxCell></object>')
        else:
            cells.append(f'<mxCell id="{cid}" value={quoteattr(value)} style={quoteattr(style)} vertex="1"'
                         f'{conn} parent="grp">{geo}</mxCell>')

    def row_width(blocks):
        x = MARGIN
        for i, b in enumerate(blocks):
            x += (BLOCK_GAP if i else 0) + b["gap"] + block_width(b)
        return x + MARGIN

    W = max(row_width(dev["top"]), row_width(dev["bottom"]), dev.get("min_width", 0))
    num_h = NUM_H if has_num else 0
    term_h = num_h + LBL_H
    half = term_h + HDR_H + FUNC_H + 4
    # a row left empty (split variants) takes no height; the brand strip sits where it meets the other row
    top_h = half if dev["top"] else 0
    H = top_h + BRAND_H + (half if dev["bottom"] else 0)

    fill, stroke, font = TERM_FILL[jci]
    lbl_style = (f"rounded=0;whiteSpace=wrap;html=1;horizontal=0;fillColor={fill};strokeColor={stroke};"
                 f"fontColor={font};fontFamily=Courier New;fontSize=10;fontStyle=1;")
    num_style = ("rounded=0;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=#333333;fontSize=9;"
                 "fontFamily=Courier New;fontStyle=1;spacing=0;")
    func_style = ("text;html=1;horizontal=0;whiteSpace=wrap;fontSize=9;verticalAlign=middle;"
                  "strokeColor=none;fillColor=none;spacing=1;")
    hdr_style = ("text;html=1;align=center;verticalAlign=middle;fontSize=9;fontStyle=1;"
                 "strokeColor=none;fillColor=none;spacing=0;")

    def place_row(blocks, top):
        x = MARGIN
        for i, b in enumerate(blocks):
            x += (BLOCK_GAP if i else 0) + b["gap"]
            if b.get("right"):
                x = W - MARGIN - block_width(b)
            if not b["terms"]:
                continue
            bw = block_width(b)
            hy = term_h if top else H - term_h - HDR_H
            if b["header"]:
                add(x - 8, hy, bw + 16, HDR_H, hdr_style, b["header"])
            tx = x
            for t in b["terms"]:
                tw = t["span"] * P
                pts = "points=[[0.5,0,0,0,0]];" if top else "points=[[0.5,1,0,0,0]];"
                attrs = {"object_type": "point", "point": t["point"], "function": t["func"],
                         "tooltip": f"{t['point']}" + (f" (terminal {t['num']})" if t["num"] else "")
                                    + (f": {t['func']}" if t["func"] else "")}
                if t["num"]:
                    attrs["terminal"] = t["num"]
                if has_num:
                    ny, ly = (0, NUM_H) if top else (H - NUM_H, H - term_h)
                    add(tx, ny, tw, NUM_H, num_style + pts, t["num"], attrs, connectable=True)
                    add(tx, ly, tw, LBL_H, lbl_style, t["label"])
                else:
                    ly = 0 if top else H - term_h
                    add(tx, ly, tw, term_h, lbl_style + pts, t["label"], attrs, connectable=True)
                fy = term_h + HDR_H if top else H - term_h - HDR_H - FUNC_H
                add(tx, fy, tw, FUNC_H, func_style + ("align=right;" if top else "align=left;"), t["func"])
                tx += tw
            x += bw

    bg, fg, big, small, right = dev["brand"]
    cells.append(f'<mxCell id="grp" value="" style="group" vertex="1" connectable="0" parent="1">'
                 f'<mxGeometry x="0" y="0" width="{W}" height="{H}" as="geometry"/></mxCell>')
    body = "rounded=1;absoluteArcSize=1;arcSize=16;whiteSpace=wrap;html=1;strokeColor=#666666;strokeWidth=2;"
    add(0, 0, W, H, body + "fillColor=#E6E6E6;")
    # The strip sits half a pixel inside the body's 2px border. Where it meets the body's top or
    # bottom edge, those two corners are rounded to match the body.
    at_top, at_bottom = top_h == 0, top_h + BRAND_H == H
    if at_top or at_bottom:
        corners = {"topLeft": at_top, "topRight": at_top, "bottomLeft": at_bottom, "bottomRight": at_bottom}
        strip = ("shape=mxgraph.basic.rect;rectStyle=square;size=8;indent=0;fillColor2=none;"
                 + "".join(f"{k}Style={'rounded' if v else 'square'};" for k, v in corners.items()))
    else:
        strip = "rounded=0;"
    add(0.5, top_h, W - 1, BRAND_H, strip + f"whiteSpace=wrap;html=1;fillColor={bg};strokeColor=#666666;"
        f"fontColor={fg};align=left;spacingLeft=16;fontSize=11;",
        f'<b><font style="font-size:20px">{big}</font></b><br>{small}')
    add(W - 330, top_h, 320, BRAND_H, f"text;html=1;align=right;verticalAlign=middle;fontColor={fg};fontSize=10;"
        "strokeColor=none;fillColor=none;", f"<b>{right}</b>")
    place_row(dev["top"], True)
    place_row(dev["bottom"], False)
    # body outline again on top, so the strip never covers the 2px border; clicks pass through it
    add(0, 0, W, H, body + "fillColor=none;pointerEvents=0;")
    return W, H, cells


def compress(xml):
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return base64.b64encode(c.compress(quote(xml, safe="~()*!.'").encode()) + c.flush()).decode()


def model(cells, dx=0, dy=0):
    body = "".join(cells)
    if dx or dy:
        body = body.replace('<mxGeometry x="0" y="0"', f'<mxGeometry x="{dx}" y="{dy}"', 1)
    return ('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>' + body + "</root></mxGraphModel>")


def tier_variants(key, dev):
    """SNC input terminals sit in two tiers. Upper: only the upper-tier inputs.
    Lower: everything else (top terminals, power, lower-tier inputs and buses)."""
    bg, fg, big, small, right = dev["brand"]
    upper = [b for b in dev["bottom"] if b["all_tiers"] or "upper tier" in (b["header"] or "")]
    lower = [b for b in dev["bottom"] if b["all_tiers"] or b not in upper]
    # each lower-tier block takes the spacing of the upper-tier block it sits in front of,
    # so the two shapes line up when stacked
    upper_gaps = [b["gap"] for b in upper]
    lower = [dict(b, gap=upper_gaps[i]) if i < len(upper_gaps) else b for i, b in enumerate(lower)]
    for suffix, label, top, bottom in (("Upper", "upper tier", [], upper),
                                       ("Lower", "lower tier", dev["top"], lower)):
        yield f"{key}_{suffix}", dict(dev, title=f"{dev['title']} ({label})", top=top, bottom=bottom,
                                      brand=(bg, fg, big, small, f"{right}<br>{label.upper()}"))


def write_device(out, key, dev):
    W, H, cells = build(dev)
    entry = {"xml": compress(model(cells)), "w": W, "h": H, "aspect": "fixed", "title": dev["title"]}
    with open(os.path.join(out, f"{key}_library.xml"), "w") as f:
        f.write("<mxlibrary>" + json.dumps([entry]) + "</mxlibrary>\n")
    page = model(cells, 40, 40).replace("<mxGraphModel>", '<mxGraphModel grid="1" gridSize="10" page="0">', 1)
    with open(os.path.join(out, f"{key}.drawio"), "w") as f:
        f.write(f'<mxfile host="FT-Draw"><diagram name={quoteattr(dev["title"])} id="{key}">'
                f"{page}</diagram></mxfile>\n")
    print(f"{key}: {W}x{H}")
    return entry


def write_library(out, name, entries):
    with open(os.path.join(out, name), "w") as f:
        f.write("<mxlibrary>" + json.dumps(entries) + "</mxlibrary>\n")


def main(out):
    os.makedirs(out, exist_ok=True)
    jci_entries = []
    for key, dev in DEVICES.items():
        entry = write_device(out, key, dev)
        if dev["jci"]:
            jci_entries.append(entry)
        if any("upper tier" in (b["header"] or "") for b in dev["bottom"]):
            tiers = [write_device(out, k, d) for k, d in tier_variants(key, dev)]
            write_library(out, f"{key}_Tiers_library.xml", tiers)
    write_library(out, "JCI_Controllers_library.xml", jci_entries)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
