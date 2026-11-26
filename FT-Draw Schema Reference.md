# FT-Draw Schema Reference

Nov 11, 2026 · @Dean

## Overview

`build_drawing.py` turns one project `points.yml` (schema\_version 4) into a Draw.io wiring drawing. It reads three kinds of input:

| File | Where | What it holds |
| --- | --- | --- |
| `points.yml` | `project/<name>/` | Controllers used, layout settings, and every point with its wiring |
| Controller template | `controllerTemplates/<model>.yml` | The controller's IO points, their terminals and which ones share a terminal |
| Background | `backgroundTemplates/Background.drawio` | Title block and border, drawn on a layer under the wiring |

&#91;embedded content: build inputs and output layers\]

`points.yml` decides what is drawn; the controller template supplies terminal numbers and shared commons; the background sits under everything.

Run it from the repo root:

```bash
python3 build_drawing.py project/testProject/points.yml -o output.drawio
```

| Option | Effect |
| --- | --- |
| `-o`, `--output` | Output file (default `output.drawio`) |
| `--controller-library <dir>` | Extra folder to search for controller templates; repeatable |
| `--background <file>` | Use a different background drawing |
| `--no-background` | Draw without a background |
| `--device-library <dir>` | Extra folder to search for device templates (repeatable) |
| `--relay-library <dir>` | Extra folder to search for relay type YAML (repeatable) |
| `--ignore-terminal-order` | Warn instead of stopping when a route's terminals are out of order |
| `--cables <file>` | Cable list. Default: `cables.yml` next to `points.yml` |
| `--cable-library <dir>` | Extra folder to search for cable type YAML; repeatable |
| `--no-terminal-strips` | Leave out the terminal strip pages |
| `--no-breakers` | Leave out the Breakers page |
| `--no-relays` | Leave out the Relays page |
| `--no-rs485` | Leave out the RS485 layout pages |
| `--no-ethernet` | Leave out the Ethernet layout pages |
| `--no-snapshot` | Trial build: don't update the current revision's snapshot (see Revision clouds) |
| `--issue` | No longer needed; accepted and ignored (every build saves the snapshot) |
| `--no-revision-clouds` | Do not compare with the last issued revision |
| `--revisions-dir <dir>` | Where snapshots are kept. Default: `revisions/` next to `points.yml` |

`controllers.yml`, `panelDetails.yml`, `terminalBlocks.yml` and `terminal_strips.yml` in the project folder are not read by the builder yet.

## points.yml: top level

A `points.yml` has nine top-level keys. `schema_version`, `controllers` and `points` are required.

```yaml
schema_version: 4
controllers: { ... }
devices: { ... }
relays: { ... }
breakers: { ... }
rs485_networks: { ... }
ethernet_switches: { ... }
layout: { ... }
points: { ... }
```

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | number | Yes | Must be `4` |
| `controllers` | map | Yes | One entry per controller, keyed by its tag (e.g. `SNC01`) |
| `devices` | map | No | Devices that are not controllers (VSDs, meters...), keyed by tag (see devices.\<tag>) |
| `relays` | map | No | Panel relays, keyed by tag (see relays.\<tag>) |
| `breakers` | map | No | Circuit breakers, keyed by tag (see breakers.\<tag>) |
| `rs485_networks` | map | No | RS485 bus runs, one layout page each (see RS485 layout pages) |
| `ethernet_switches` | map | No | Network switches, one Ethernet layout page each (see Ethernet layout pages) |
| `layout` | map | No | Drawing positions and terminal block order (see Layout settings) |
| `points` | map | Yes | One entry per IO point, keyed by its tag (e.g. `TT12-OAT`). Drawn in file order |

### controllers.\<tag>

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `template` | text | Yes | Controller template name, e.g. `JCI_SNC25152`. Matched to a `.yml` file name, ignoring case; a vendor prefix is allowed either way (`SNC25152` finds `JCI_SNC25152.yml`) |
| `drawing_name` | text | No | Page name in Draw.io. Taken from the first controller; default `Field Connections` |
| `point_template` | text | No | Not used by the builder |
| `rs485_mac_address` | number | No | Shown on the RS485 layout page and used in the default cable tags |
| `description` | text | No | Not used by the builder |

Templates are searched in this order: each `--controller-library` folder, the folder holding `points.yml`, `controllerTemplates/`, then the repo root.

### devices.\<tag>

Equipment on a network that is not a controller, such as a VSD or an energy meter. Defined once here, so the same tag can be used elsewhere later; put it on an RS485 network by listing the tag in that network's `order:`.

```yaml
devices:
  SAF-01-VSD:
    template: ABB_ACS580
    description: Supply Air Fan VSD
    rs485_mac_address: 9
```

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `template` | text | Yes | Device template name, e.g. `ABB_ACS580`, matched to a `.yml` file name the same way as controller templates |
| `rs485_mac_address` | number | No | Shown on the RS485 layout page and used in the default cable tags |
| `land_earth` | yes/no | No | Land the cable screen on the device's shield terminal. Default: the network's `land_earth`. Has no effect if the template has no shield terminal |
| `max_master` | number | No | BACnet MS/TP max master. Shown on shapes with a `{max_master}` placeholder |
| `description` | text | No | Shown on shapes with a `{description}` placeholder |

Any other plain value on a device can be shown the same way through a placeholder of its name.

A device tag may not also be a controller tag. Device templates are searched in each `--device-library` folder, `deviceTemplates/` next to `points.yml`, then `deviceTemplates/` in the repo.

### Device template

`deviceTemplates/<model>.yml`. Only `drawing.shape` and `networks` are read. A device's network uses the same roles as a controller's (see drawing.shape and networks), but any of them may be left out: a core with no terminal on the device passes straight through it, like the screen does at a controller. `data_plus` or `data_minus` is needed. The network used is the one named like the RS485 network's `bus:`, else the template's only network.

```yaml
drawing:
  shape: ABB_ACS580       # drawioTemplates/libraries/ABB_ACS580.drawio; plain box if left out
networks:
  efb:
    interfaces:
      data_plus:  {role: data_plus,      terminal: 29, display_name: B+,   shape_point: B+}
      data_minus: {role: data_minus,     terminal: 30, display_name: A-,   shape_point: A-}
      reference:  {role: network_common, terminal: 31, display_name: DGND, shape_point: DGND}
```

### relays.\<tag>

A relay in the panel. Wiring routes start or end on its pins (see Relay pins), the pins are drawn on the points page like panel terminals, and the relay itself is drawn on the Relays page.

```yaml
relays:
  R1:
    type: DPDT                 # relayTemplates/DPDT.yml
    description: Phase fail relay
    coil_circuit: 24VAC        # colour of the wire to A1
    # coil_return_circuit: 24VAC_COM
    # model: Finder 40.52
```

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `type` | text | Yes | Relay template name, e.g. `DPDT`, matched to a `.yml` file name the same way as controller templates |
| `description` | text | No | Shown on the Relays page |
| `model` | text | No | Part number, shown on the Relays page |
| `coil_circuit` | text | No | A `layout.wire_circuits` name. A wire to the first coil pin (A1) with no circuit of its own is drawn in it, and a warning is printed if the wire to A1 comes from a terminal block on another circuit |
| `coil_return_circuit` | text | No | The same for the second coil pin (A2). Default: `<coil_circuit>_COM` if that circuit exists (24VAC -> 24VAC_COM), else `coil_circuit` |

Any other key stops the build. The number of contacts and the pin numbers come from the type, not from here. `relays:` must be at the top level: under `layout:` it stops the build. A relay tag may not also be a controller or device tag, or contain `:`. A relay no wire uses gets a warning.

Relay templates are searched in each `--relay-library` folder, `relayTemplates/` next to `points.yml`, then `relayTemplates/` in the repo.

### Relay template

`relayTemplates/<type>.yml`, with IEC terminal numbers. `SPDT.yml` and `DPDT.yml` are included.

```yaml
drawing:
  shape: Relay DPDT            # drawioTemplates/libraries/Relay DPDT.drawio
coil: [A1, A2]                 # A1 = coil +, A2 = coil -
poles:                         # one changeover contact per pole
  1: {com: 11, nc: 12, "no": 14}
  2: {com: 21, nc: 22, "no": 24}
```

Quote `"no"`: unquoted, YAML reads it as false (the builder copes with either). In the library shape, the dot at the end of each pin is an object with `point="<pin>"` (in draw.io: select the dot, Edit Data, add a `point` property), the same as controller shapes. A `{tag}` placeholder in the shape shows the relay tag. If the shape file is missing, a plain box is drawn instead.

### breakers.\<tag>

A circuit breaker in the panel. Each one is drawn on the Breakers page, grouped by voltage, with the wires on each pin. A wire from a breaker pin to a terminal also shows on that terminal's strip page, with the pin drawn as a terminal box (`CB2:2`).

```yaml
breakers:
  CB2:
    voltage: 24VAC
    poles: 1
    rating: 4A
    curve: C
    description: Controller 24VAC
    connections:                       # pin: the wires on it
      1: [{to: TX1 24V, label: 24VAC-1}]                              # line side
      2: [{to: X5-001, label: 5-001}, {to: X5-002, label: 5-002}]     # load side
```

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `voltage` | text | Yes | The group on the Breakers page, e.g. `240VAC`, `24VAC`, `24VDC`, `12VDC`. Spaces and case don't matter (`24 vac` is `24VAC`) |
| `poles` | 1-4 | No | Default 1. Pins are IEC numbered: pole *n* has line pin 2*n*-1 and load pin 2*n* (2P = 1/2 and 3/4) |
| `rating`, `curve` | text | No | Shown in the breaker box, e.g. `6A`, `C` |
| `model` | text | No | Shown in the breaker box |
| `description` | text | No | Shown above the breaker |
| `circuit` | text | No | A `layout.wire_circuits` name for the colour of its wires. Default: the voltage, if a circuit has that name (24VAC, 24VDC) |
| `connections` | map | No | Pin -> list of wires `{to, label}` (a single wire can be written without the list). `to` is a terminal (`X5-001`), another relay or breaker pin (`CB1:2`, `R1:A1`), or any text (`TX1 24V`). `label` is the wire number |

Any other key stops the build. A breaker tag may not also be a controller, device or relay tag, or contain `:`. A wire to a terminal whose block is on a different circuit (a 24VDC breaker feeding X5, 24VAC) gives a warning. Connections are panel wiring: they appear on the Breakers page and strip pages, not on the points page.

Point wiring can also start or end on a breaker pin, `{breaker: CB4, pin: 2}`, the same way as a relay pin (see Relay pins). It is then drawn on the points page in the `breakers` column of `terminal_blocks_order` (default: the `other` column), and listed on the Breakers page too.

## points.yml: a point

Each entry under `points:` is one controller IO wired to one field device. Its key is the point tag shown on the drawing.

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `controller` | text | Yes | A tag listed under `controllers` |
| `equipment` | text | No | Shown before the tag, e.g. `AHU04 - TT12-OAT` |
| `description` | text | No | Second line under the tag |
| `controller_point.point` | text | Yes | IO name in the controller template, e.g. `UI1`. Each IO can be used by only one point |
| `field_device.label` | text | No | Device name drawn at the right; default is the point tag |
| `field_device.interfaces` | map | Yes, unless no route goes to a `field_interface` | The device's terminals, at least one. A point wired only inside the panel (e.g. a BI wired to a relay contact) can leave `field_device` out |
| `wiring` | map | No | The connections to draw, one entry per wire run (see Wiring routes) |

### field\_device.interfaces.\<name>

The interface name (`signal`, `supply`, `sig`, `pwr`...) is your own; wiring refers to it with `field_interface`.

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `order` | whole number ≥ 1 | Yes | Row on the device, top first. Must be unique within the device |
| `label` | text | No | Text in the terminal box; default is the name in capitals |

## Wiring routes

Every entry under `wiring:` is drawn. A route runs from a start, through zero or more panel terminals, to an end; each wire between two of those gets one label.

```yaml
wiring:
  signal:                                   # route name: your own
    from: {point: UI1, interface: signal}   # controller terminal
    via: [X8-001B]                          # panel terminals in between
    labels: [8-001B, 8-001B]                # one per wire = len(via) + 1
    cable: {tag: CF-8-1, core: 1-white}     # optional: cable on the field wire
    to: {field_interface: signal}           # field device terminal
```

| Key | Allowed forms | Rule |
| --- | --- | --- |
| `from` | `{point, interface}`, `{terminal}`, `{relay, pin}` or `{breaker, pin}` | `interface` must exist on that IO in the controller template |
| `via` | list of terminal names | May be empty `[]`. Can't include a relay or breaker pin |
| `labels` | list of text | Exactly `len(via) + 1` entries. An empty entry draws no label |
| `to` | `{field_interface}`, `{terminal}`, `{relay, pin}`, `{breaker, pin}` or `{cut_back: true}` | `field_interface` must be declared under the point's `field_device.interfaces`. `cut_back` is only for cable screens (see Cable screens) |
| `cable` | `{tag, core}` | Optional. The cable the wire out to the field device runs in. Only on routes that end at a `field_interface` or `cut_back`. `tag` must be in `cables.yml`; `core` must be one of that cable type's cores |

### Cables

Cables are kept in three places, so each fact is written once:

| What | Where | Example |
| --- | --- | --- |
| Cable type (the spec you buy) | `cableTypes/*.yml` (a library, like controller templates) | `TP1-1.0-SCR` |
| Cable (one physical cable on this job) | `cables.yml` next to `points.yml` | `CF-8-1`, type `TP1-1.0-SCR` |
| Core (which conductor a wire uses) | `cable:` on the wiring route | `{tag: CF-8-1, core: 1-white}` |

Cable types are read from `cableTypes/` next to `points.yml`, then `cableTypes/` beside the builder, then any `--cable-library` folders. A type key may only be defined once.

```yaml
# cableTypes/standard.yml
cable_types:
  TP1-1.0-SCR:
    symbol: A                     # optional short code for legends/schedules
    description: 1 pair 1.0mm² twisted pair, screened
    conductor_mm2: 1.0
    sheath_colour: black
    pairs: 1
    pair_colours: [white, black]
    screen: true
```

| Key | Required | Meaning |
| --- | --- | --- |
| `pairs` + `pair_colours` | One of these or `cores` | Cores are named `<pair>-<colour>`: `1-white`, `1-black`, `2-white`... |
| `cores` | One of these or `pairs` | List of core colours, e.g. `[white, black, red]`. A core can also be a two-colour map `{colour: blue, draw: "#00ADEF", stripe: white, stripe_draw: "#B3B3B3"}` (keys as in Panel wire colours); it is named `<colour>/<stripe>`, e.g. `blue/white`, and drawn striped |
| `screen` | No | `true` adds a core called `screen` |
| `symbol` | No | Short code such as `A`. Not drawn yet; for legends and cable schedules |
| `description`, `conductor_mm2`, `sheath_colour`, `voltage_rating`, `fire_rating`, `manufacturer`, `part_number` | No | For reference; not checked |

```yaml
# cables.yml
cables:
  CF-8-1:
    type: TP1-1.0-SCR             # a cable type key (not its symbol)
    route_from: SNC01 panel
    route_to: TT12-OAT
    estimated_length_m:
    installed_length_m:
    notes:
```

On the drawing, a wire with a `cable` gets a small 6px `<tag> / <core>` line just under its wire label, e.g. `CF-8-1 / 1-white`. The wire label itself is unchanged: it comes from `labels`, which follows the terminal.

### Cable screens and earth terminals

A cable screen is earthed at the panel end only, on an earth terminal block, and cut back and insulated at the field device. Mark the earth block with `earth: true`:

```yaml
layout:
  terminal_block_info:
    X0:
      label: Earth
      type: single
      color: green
      reversed: true
      earth: true          # screens may only start on this block
    terminal_blocks_order:
      X0: {order: 3}       # same column as the IO terminals
```

Then write the screen as its own route, from an earth terminal to `cut_back`:

```yaml
wiring:
  screen:
    from: {terminal: X0-001}
    via: []
    labels: [SCR]
    cable: {tag: CF-8-1, core: screen}
    to: {cut_back: true}   # screen cut back and insulated at the device
```

- Earth terminals are drawn with a 2px border in the block's colour.
- The screen goes on the row just under its cable's other cores. Panel-to-panel links on the same point move down below it.
- The screen is drawn as a dashed line in the earth block's colour. It always ends at the same place, whatever column the earth terminal is in: a short tick 106px left of the field device (x 1122 with the default `field_device_x`), with its labels centred 50.5px left of the tick, in line with the field-wire labels. It never reaches the field device. If the earth terminal is so far right that the labels would overlap it, the labels go just after the terminal and the tick just after them.
- The earth terminal strip page lists it as `<point>-(screen)`, e.g. `TT12-OAT-(screen)`. An earth block always gets a strip page of its own, even when it shares an order with other blocks.
- Use one earth terminal per screen; the "core already used" check stops a screen being earthed twice.
- A cable type with `screen: true` whose screen no route earths gives a warning.

### Panel wire numbers

Wire numbers are written by hand in `labels` and never changed by the builder. It warns when one doesn't follow the rule:

| Wire | Number | Example |
| --- | --- | --- |
| Lands on a panel terminal (controller -> IO terminal, IO terminal -> field) | The terminal name without the leading letters | `8-001B` |
| Link between two terminal blocks | `<from block><to block>-<nnn>` | `38-001` (X3 -> X8) |
| Screen to earth | The earth terminal's number | `0-001` |

Use the same number on both ends of a wire, three-digit terminal numbers, and the level letter only on double or triple blocks.

### Panel wire colours

Each panel wire belongs to a circuit, and each circuit has a wire colour. Wires are drawn in that colour, on the points page and the terminal strip pages.

```yaml
layout:
  wire_circuits:
    24VDC:     {colour: red}
    0VDC:      {colour: black}
    24VAC:     {colour: blue}
    24VAC_COM: {colour: grey}
    SIGNAL:    {colour: white, draw: "#808080"}   # draw: line colour on the page
    EARTH:     {colour: green-yellow, draw: "#60A917"}
    0VDC_STRIPED: {colour: blue, stripe: white}         # two-colour wire
  terminal_block_info:
    X3: {circuit: 24VDC, ...}
    X4: {circuit: 0VDC, ...}
```

A route takes its circuit from the first of these that applies:

1. `circuit: <name>` on the route itself.
2. The `circuit` of any terminal block it touches. A route touching two blocks with different circuits (e.g. X3 and X4) stops the build.
3. The controller interface's `role` in the controller template, via `layout.role_circuits` (default `signal_common: 0VDC`).
4. `layout.default_circuit` (default `SIGNAL`).

A field wire in a cable is drawn in its core's colour instead (`1-white` is white, `1-black` is black). Screens stay dashed.

| Key | Required | Meaning |
| --- | --- | --- |
| `colour` | Yes (or `draw`) | The wire's colour |
| `draw` | No | Line colour on the page, when it should differ from `colour` |
| `stripe` | No | Second colour of a two-colour wire, e.g. blue with a white stripe |
| `stripe_draw` | No | Line colour for the stripe, when it should differ from `stripe` |

Any other key stops the build (keys are case-sensitive, so `Draw` is not `draw`).

A wire with a `stripe` is drawn with draw.io's wire shape (`shape=wire;dashed=1;dashPattern=8 2`): the main colour (`fillColor`) takes 8 parts and the stripe (`strokeColor`) 2, so orange/white reads as orange with a white stripe, not white with orange. Draw white as a grey (e.g. `#B3B3B3`), or it disappears on a white page.

Colours: `red`, `black`, `blue`, `dark-blue`, `light-blue`, `white`, `grey`, `brown`, `orange`, `yellow`, `green`, `green-yellow`, `violet`, `pink`, or a `#hex` value. White is drawn mid grey and green-yellow plain green so they show on a white page; `draw:` overrides the line colour. Without `wire_circuits`, panel wires are drawn black as before.

### Terminal names and order

A terminal is named `<block>-<number>`, e.g. `X8-001B`. The part before the first dash is the terminal block, and `layout.terminal_blocks` gives each block its column. A name with no dash belongs to `other`.

- Terminals on a route must run controller side to field side: block order may stay the same or rise, never fall.
- A route between two panel terminals that is written backwards (e.g. `from: X8-002B`, `to: X4-001`) is flipped automatically, with its `via` and `labels`, and a note is printed.
- Any other out-of-order route stops the build unless `--ignore-terminal-order` is used.
- A terminal name used in several routes is drawn once; later routes wire back to it.

### Relay pins

`{relay: R1, pin: A1}` as a route's `from` or `to` lands the wire on a relay pin. `relay` must be under `relays:` and `pin` must be one of its type's pins (`A1`, `A2`, `11`, `12`, `14`...). On the points page the pin is drawn as a terminal named `R1:A1` in the `relays` column of `terminal_blocks_order` (default: the `other` column), so `relays: {order: 4}` there moves it. Like any terminal it is drawn once and later routes wire back to it, and routes must still run in column order; a route between a panel terminal and a relay pin written backwards is flipped. A cable can't end on a relay pin.

```yaml
  PFR01-PF:
    controller: SNC01
    description: Phase Fail Status
    controller_point: {point: BI1}
    wiring:
      status:
        from: {point: BI1, interface: signal}
        via: [X7-001A]
        labels: [7-001A, 7-001A]
        to: {relay: R1, pin: 14}       # N.O. contact
      coil:
        from: {terminal: X5-001}
        via: []
        labels: [5-001]
        to: {relay: R1, pin: A1}
```

On a terminal strip page a wire to a relay pin shows `R1:A1` as its far end. Wire numbers to a relay pin are not checked against the numbering rule.

### Shared controller terminals

When the controller template gives two IO the same `shared_connection` (UI1 and UI2 share `C 1/2`), that terminal is drawn once, on the first point that uses it. A later point may start a route from either IO's interface, e.g. `from: {point: UI1, interface: common}` on the UI2 point. If the second IO needs no wire of its own, leave the route out of `points.yml`.

A route identical to an earlier one (same start, `via`, `labels` and end) is still drawn, and a warning is printed in case it was copied by mistake.

## Controller template

One YAML file per controller model describes its IO, so the same `points.yml` format works for any BMS or BAS controller. Add a new controller by adding a new file to `controllerTemplates/`.

```yaml
schema_version: 1
controller:
  manufacturer: Johnson Controls
  model: SNC25152

points:
  UI1:
    point_type: UI
    display_name: UI1
    interfaces:
      signal:
        role: input
        terminal: 1
      common:
        role: signal_common
        terminal: 2
        display_name: C 1/2
        shared_connection: UI_COMMON_1_2
```

### points.\<IO>

`points` may sit at the top level or under `controller:`. The key (`UI1`, `BO3`, `CO1`) is what `controller_point.point` refers to.

| Key | Used by builder | Meaning |
| --- | --- | --- |
| `display_name` | Yes | Text in the first row box; default is the IO key |
| `interfaces` | Yes | The IO's terminals, drawn one row each in the order listed |
| `point_type` | No | UI, BI, BO, AO, CO, SUPPLY — for reference |
| `drawing_layout` | No | For reference |

### points.\<IO>.interfaces.\<name>

| Key | Used by builder | Meaning |
| --- | --- | --- |
| `terminal` | Yes | Controller terminal number shown in the small box |
| `display_name` | Yes | Row text for the second and later rows. Default: the name shortened, e.g. `output_common` → `OUT COM` |
| `shared_connection` | Yes | Same value on two IO = one physical terminal. Drawn once and reused |
| `role` | No | For reference |

`controller`, `power` and `capabilities` sections are for reference and are not read by the builder. `drawing.shape` and `networks` are read only for RS485 layout pages.

### drawing.shape and networks (RS485 pages)

```yaml
drawing:
  shape: JCI_SNC25152_Lower     # drawioTemplates/libraries/JCI_SNC25152_Lower.drawio
networks:
  sa_bus:
    interfaces:
      power:      {role: network_power,  terminal: 1, shape_point: SA_PWR}
      common:     {role: network_common, terminal: 2, shape_point: SA_COM}
      data_minus: {role: data_minus,     terminal: 3, shape_point: SA-}
      data_plus:  {role: data_plus,      terminal: 4, shape_point: SA+}
```

| Key | Meaning |
| --- | --- |
| `drawing.shape` | Library shape drawn for this controller. Without it, `<template>_Lower.drawio` then `<template>.drawio` are tried, then a plain box is drawn |
| `networks.<bus>.interfaces.<name>.role` | Which bus core the terminal carries: `shield`, `network_power` or `shield_or_network_power` (the earth core), `network_common`, `data_minus`, `data_plus`. All four are needed |
| `networks.<bus>.interfaces.<name>.shape_point` | The `point` name of that terminal on the library shape. Required when a shape is used |

#### Placeholders in a shape

A label in a library shape can hold placeholders in braces, which are filled on the RS485 page:

| Placeholder | Filled with |
| --- | --- |
| `{tag}` | The controller or device tag |
| `{mac}` | Its `rs485_mac_address` |
| `{baud}`, `{data_bits}`, `{parity}`, `{stop_bits}` | The RS485 network's settings |
| `{<key>}` | Any other plain value on the controller or device entry (e.g. `{max_master}`, `{description}`), else on the network |

An unknown or unset placeholder is left blank. Inline font sizes (`font-size: 24px`) are shrunk with the shape. When a shape has placeholders, its name strip is not replaced with the tag and MAC address; write them where you want them, e.g. `<b>{tag}</b><br>MAC: {mac}` (as on `ABB_ACS580`).

Shapes are searched in the folder holding `points.yml`, then `drawioTemplates/libraries/`. They must be saved uncompressed and be one grouped shape.

## Breakers page

Added after the terminal strip pages when `breakers:` has any entries. Breakers are grouped by voltage in the order of `layout.breaker_groups` (default `[240VAC, 24VAC, 24VDC, 12VDC]`); any other voltage gets its own group after those, and empty groups are left out. Groups flow down three columns per page, with the group heading repeated at the top of a column it continues into, and onto more pages (`Breakers (2)`...) if needed.

Each breaker is drawn as a box with its tag, rating, curve, poles and model, one row per pole: line pin (odd) on the left, load pin (even) on the right. Like a terminal strip, every wire on a pin is drawn to its far end, a terminal box or text, with its wire number; a pin with several wires is drawn taller. Wires from point wiring that land on a breaker pin are listed too.

## Relays page

Added after the terminal strip pages when `relays:` has any entries (more pages if they don't fit). Each relay is drawn from its library shape with its tag, description, type, model and coil circuit above it. Every pin with a wire gets a short lead, in the wire's colour, to a vertical label listing what lands on it as `wire number > far end` (e.g. `7-001A > X7-001A`); pins in the top half of the shape lead upwards, the rest downwards. Unused pins have no lead.

## RS485 layout pages

Each entry under `rs485_networks` adds one page (more if it needs more than three rows). The controllers are drawn left to right in `order`, at the size of the library shapes, joined by a cable symbol. The four bus cores run under them; at each controller the incoming and outgoing cores land on the same bus terminal (double ferrule) at the ferrule circles. The RS485 note (`drawioTemplates/notes/RS485_Note.drawio`) is drawn at the top right.

```yaml
rs485_networks:
  network_1:
    order: [SNC01, SNC02, XPM09090, terminals-1]
    cable_type: RS-485                   # cableTypes/*.yml
    cores: [+, -, common]                # what each RS-485 core carries; the screen is earth
    terminals:
      terminals-1: [X0-001, -, -, -]     # [earth, common, +, -]
```

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `order` | list | Yes | Controller and device tags and `terminals` entries in run order. A `terminals` entry may only be first or last. A bare list (`network_1: [SNC01, SNC02]`) also works |
| `terminals.<name>` | list or map | No | Panel terminals at the start or end of the run. List order is `[earth, common, +, -]`, with `-` (or `~`) for a core that is not landed. Map form: `{earth: X0-001, minus: X0-003, wiring: panel}` (also `common`, `plus`, `labels`) |
| `terminals.<name>.wiring` | text | No | `panel` (default): the leg between the controller and these terminals is panel wiring. No cable is drawn, only the landed cores run, each labelled with its wire number (X0-001 → `0-001`) and coloured by its terminal block's circuit. The controller sends out only the landed cores. `cable`: drawn as a cable like the rest of the run |
| `terminals.<name>.labels` | map | No | Wire numbers to use instead, e.g. `{earth: X0-001}` |
| `bus` | text | No | Network in each controller template. Default `sa_bus`; a template with only `sa_fc_bus` is matched too |
| `cables` | list | No | Cable tag for each gap in `order`. Default `<prefix>-<MAC><MAC>` with each MAC address as two digits and `00` for a terminals entry, e.g. `N1-0706`, `N1-0800` |
| `cable_prefix` | text | No | Prefix of the default cable tags. Default `N` and the number at the end of the network name (`network_2` → `N2`); a name with no number uses its position under `rs485_networks` |
| `cable_type` | text | No | Cable type (from `cableTypes/`) used for every cable on the run. Its core colours are used for the lines |
| `cable` | text | No | Instead of `cable_type`: a `cables.yml` tag whose type is used. That cable then counts as used (no "no wire uses it" warning) |
| `cores` | list | With `cable_type` | What each core of the cable type carries, in the type's `cores` order: `+`, `-`, `common` (or `earth`). The screen is the earth core when earth is not listed |
| `colours` | map | No | Override a line's colour, e.g. `{earth: green}` or `{plus: {colour: blue, stripe: white}}`. Without a cable type the defaults are earth green, common red, minus black, plus grey |
| `drawing_name` | text | No | Page name and title block Drawing Name. Default `RS485 Layout - <network>` |
| `baud`, `data_bits`, `parity`, `stop_bits` | value | No | Network settings, e.g. `baud: 38400`, `data_bits: 8`, `parity: "N"`, `stop_bits: 1`. Shown on library shapes that have `{baud}`, `{data_bits}`, `{parity}`, `{stop_bits}` placeholders. Other spellings such as `BAUD`, `Data Bits` and `StopBit` are read too. Any other plain value on the network can be shown through a placeholder of its name |
| `land_earth` | yes/no | No | Default `no`: the earth core (cable screen) is joined straight through at each controller and only lands on panel terminals. `yes` lands it on each controller's first bus terminal like the other cores. A device can override this with its own `land_earth` |

Cores are drawn top to bottom as earth, common, minus, plus, matching JCI terminals 1-4. The earth core is the cable screen: it runs through every controller without landing (SA PWR / FC SHD are left unconnected) and is earthed only on the `terminals` entry.

Terminals named under `terminals` also appear on the terminal strip pages. With panel wiring the other end is the controller's bus terminal (e.g. `CGM01-SA_COM-(2)`), or for the earth core carried through the controller, the screen of the cable on its far side (e.g. `N1-1314-(screen)`), and likewise for a core that passes through a device with no terminal for it; with cable wiring it is the cable core (e.g. `N1-1400-(SHD)`).

When a row is full the run continues on the next row: the cable is drawn at both ends with "To …" and "From …".

| `layout.rs485` key | Default | Meaning |
| --- | --- | --- |
| `scale` | `0.2594` | Size of the library shapes on the page |
| `note` | `drawioTemplates/notes/RS485_Note.drawio` | Note copied onto every RS485 page, at its own position. `false` leaves it out |

## Ethernet layout pages

Each entry under `ethernet_switches` adds a page named `Ethernet Layout - <tag>`. The switch is drawn as a box with its display name and model and one row per port (`Port 01`, `Port 02` ...). Each connected port is wired left to the name of what plugs into it; unused ports are drawn with no wire.

```yaml
ethernet_switches:
  Switch_1:
    display_name: Switch
    model: FT-5
    ports: 5
    connections:            # port number: what plugs into it
      1: SNC01
      2: SNC02
    uplink: {port: 5, to: DF-01}
```

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `ports` | number | Yes | Number of ports on the switch. Up to about 45 fit on a page |
| `connections` | map | No | Port number → what plugs into it: a controller tag or any text |
| `uplink` | map | No | `{port, to}`: the uplink port and what it goes to. Drawn like a connection |
| `display_name` | text | No | Large title in the box. Default the switch tag |
| `model` | text | No | Second line in the box |
| `drawing_name` | text | No | Page name and title block Drawing Name. Default `Ethernet Layout - <tag>` |

## Layout settings

Everything under `layout:` is optional. Values are Draw.io units (px).

| Key | Default | Meaning |
| --- | --- | --- |
| `controller_origin` | `{x: 40, y: 80}` | Top-left of the first point |
| `row_height` | 32 | Spacing between rows inside a point |
| `point_pitch_y` | 96 | Minimum distance from one point's top to the next |
| `point_vertical_gap` | 8 | Clear space under the lowest row of a point |
| `terminal_origin_x` | 435 | x of terminal column 1 |
| `terminal_column_spacing` | 210 | Distance between terminal columns |
| `field_device_x` | 1228 | x of the field device terminal boxes |
| `field_device_width` | 150 | Field terminal box plus device name |
| `field_device_jog_offset` | 12 | How far left of the field device (and right of the controller) a wire bends when it changes row |
| `wire_circuits` | none | Circuit name -> wire colour (see Panel wire colours) |
| `role_circuits` | `{signal_common: 0VDC}` | Controller interface role -> circuit |
| `default_circuit` | `SIGNAL` | Circuit for wires nothing else decides |
| `terminal_blocks` | none | Column for each terminal block: `X8: {order: 3}`. Lower order = closer to the controller. `other` covers names with no block; default is one past the highest. `relays` and `breakers` set the column for relay and breaker pins used in point wiring (default: the `other` column) |
| `breaker_groups` | `[240VAC, 24VAC, 24VDC, 12VDC]` | Group order on the Breakers page |
| `background` | `backgroundTemplates/Background.drawio` | Background drawing, relative to the repo root |

### How the page is laid out

- Points are drawn top to bottom in file order. A point is as tall as its longest list: controller rows, field device rows, or wiring rows used.
- The next point starts at `max(point_pitch_y, rows × row_height + point_vertical_gap)` below the previous one.
- A terminal's column is `terminal_origin_x + (order − 1) × terminal_column_spacing`. Its row is the row of the first route that uses it.

### How a wiring route gets its row

Rows are chosen by the builder, so the order routes are written in `points.yml` does not change the drawing.

1. Routes starting at the controller take that controller terminal's row.
2. Routes starting at a panel terminal take the row of the field terminal they end on, if that row is free.
3. A cable screen takes the row just under its cable's other cores, if that row is free.
4. Otherwise the route takes the first row where it does not overlap another route left to right.

Routes are placed in this order: controller routes, then other routes out to the field (screens included), then panel-to-panel links.

Wire labels sit on their own wire, halfway between the two boxes it joins. A cable tag / core line, if any, sits just below the field wire.

## projectDetails.yml: title block

Optional. Read from next to `points.yml`, or from the file given with `--project-details`. On every page, each value is written into the background box whose draw.io id is the key plus `_text`.

```yaml
Project:
  Project: SYD05        # -> box Project_text
  Client: MSFT          # -> box Client_text
  Drawing_Set: SYD08.COLO1.CE1
  Designer: Dean Furley
```

- Keys may sit under `Project:` or at the top level. Key names are your own. To add a field, give its value box the id `<key>_text` (in draw.io: select the box, Edit Data, ID).
- Only the box with that exact id is filled. The group around it and the small caption ("Client:") are not read, so name them as you like (by convention the group is the key, e.g. `Client`).
- The value replaces the box's placeholder text and keeps its font size and bold.
- `Drawing_Name_text` gets the page name (e.g. `SNC01 - UI Connections`) unless `projectDetails.yml` sets `Drawing_Name`. On terminal strip pages it is the short form, blocks only: `Terminal Strip X3 / X4`, `Terminal Strip X8`. The page tab and the heading at the top of the page keep the full name (`Terminal Strip X8 - IO`).
- A value with no matching box gives one NOTE listing the missing ids, and is left off.

### Background box ids

| Box id | Filled with |
| --- | --- |
| `Project_text`, `Client_text`, `Vendor_text`, `Drafter_Company_text`, `Drawing_Set_text`, `Designer_text`, `Drafter_text`, `Checked_text` | Same-named key in `projectDetails.yml` |
| `Drawing_Name_text` | Page name |
| `Rev_Number_text`, `Rev_Details_text` | Rev and Description of the last line of `revHistory.csv` |
| `Rev_Number_History`, `Rev_Date_History`, `Rev_Description_History`, `Rev_Checked_History` | Revision history row: Rev, Date, Description, Reviewer |

The history ids are set in `REV_HISTORY_IDS` and the `_text` suffix in `TEXT_SUFFIX`, both near the top of `build_drawing.py`.

## revHistory.csv: revisions

Optional. Read from next to `points.yml`, or from the file given with `--rev-history`. Add each new revision as the last line.

```csv
Rev,Date,Description,Drafter,Reviewer
1,2026-11-05,for review,DF,DF
2,2026-11-06,issued for construction,DF,RF
```

- The last line fills `Rev_Number_text` and `Rev_Details_text` (unless `projectDetails.yml` sets `Rev_Number` / `Rev_Details`).
- Every line gets a row in the revision history table, newest at the top. The four `*_History` boxes are the template row, and the oldest revision goes in it (just above the REV / DATE header). Each newer revision is a copy of that row, drawn one row higher (by the height of `Rev_Number_History`), so the list grows up the page.
- Dates written `YYYY-MM-DD` or `YY-MM-DD` are shown as `DD/MM/YY`. Anything else is shown as written.

### Revision clouds

Each build is compared with the last issued revision, and what changed is drawn inside a red revision cloud with a triangle holding the current revision number.

1. Every build saves its clean output (no clouds) as `revisions/rev<Rev>.drawio`, using the `Rev` of the last line of `revHistory.csv`, replacing that revision's snapshot. Use `--no-snapshot` for a trial build that should not replace it.
2. To start the next revision, add its line to `revHistory.csv` **before** changing `points.yml`. That freezes the previous revision's snapshot as the last build made while it was current; earlier snapshots are never touched again.
3. Every build from then on is compared with the snapshot of the latest earlier revision that has one, and clouds what changed. If the revision just before has no snapshot, a NOTE says which one it was compared with instead. The output keeps its clouds; the snapshot does not.

| Clouded | Not clouded |
| --- | --- |
| Anything added or removed: points, wires, terminals, controllers, cables, pages | The background and title block |
| Changed text (wire numbers, labels, MAC addresses, tags) | An item that has only moved: its text, colour or connections must change too |
| A changed colour, line style or wire end | Edits made by hand in draw.io after a build |

Items are matched by draw.io id, and ids name what an item is (the route and which wire, the terminal at the other end of a strip wire, the two things an RS485 cable joins), never its position or place in a list, so items that only move are not clouded. Changes within 30px of each other share one cloud. Removed items are clouded where they used to be, but only if something is drawn at that spot now; a removal from a spot that is now empty (e.g. after the page layout moved) is not clouded, and whatever replaced it is clouded where it now is. Clouds are kept inside the page border.

Pages are matched by name. A page whose name is new, such as the page of a renamed RS485 network, is compared with an old page of the same kind (the part of the name before " - ") that no other page matched, so a rename clouds only what really changed (e.g. the cable tags). The clouds are on their own layer, "Revision clouds", so they can be hidden, moved or deleted in draw.io.

## Errors, warnings and notes

An ERROR stops the build and writes no drawing (exit code 2). A WARNING or NOTE is printed and the drawing is still made. Messages name the point and route, e.g. `TT12-OAT.wiring.signal`.

| Message starts with | Level | Fix |
| --- | --- | --- |
| `schema_version must be 4` | Error | Set `schema_version: 4` |
| `points: must contain at least one point` | Error | Add a point under `points:` |
| `controllers: must list at least one controller` | Error | Add a controller under `controllers:` |
| `controller template ... not found` | Error | Check `template:` matches a file in `controllerTemplates/` |
| `no 'points' found in controller template` | Error | Add a `points:` section to the template |
| `unknown controller` | Error | Use a tag listed under `controllers:` |
| `controller_point.point is required` | Error | Add `controller_point: {point: UI1}` |
| `point ... does not exist on ...'s controller template` | Error | Use an IO key from the template |
| `... is already used by ...` | Error | Two points use the same IO; pick another |
| `field_device.interfaces is required` | Error | Add at least one device terminal |
| `field_device.interfaces orders must be unique whole numbers >= 1` | Error | Give each device terminal its own `order` |
| `missing from, via, labels, to` | Error | Every route needs all four keys |
| `via and labels must be lists` | Error | Use `[...]`, even when empty |
| `needs N labels (one per wire)` | Error | `labels` = `len(via) + 1` |
| `connects different circuits` | Error | A wire touches blocks of two circuits; fix the wiring, or set `circuit:` on the route |
| `circuit ... is not in layout.wire_circuits` | Error | Add the circuit, or fix the name |
| `unknown wire colour` | Error | Use a listed colour name or a `#hex` value |
| `cable must be {tag, core}` | Error | e.g. `cable: {tag: CF-8-1, core: 1-white}` |
| `cable is for the wire out to the field device` | Error | Only routes ending at a `field_interface` take a `cable` |
| `cable ... is not in cables.yml` | Error | Add the cable to `cables.yml`, or fix the tag |
| `cable ... has no core ...` | Error | Use one of the cores listed in the message |
| `core ... of ... is already used by ...` | Error | Each core carries one wire |
| `cable ...: type ... is not in the cable type library` | Error | Use a type key from `cableTypes/*.yml` (not its symbol) |
| `cable ... is in cables.yml but no wire uses it` | Warning | Remove it, or add the wires that use it |
| `wire number ... doesn't follow the numbering rule` | Warning | Change the label to the expected number, or leave it if it is deliberate |
| `cable ... has a screen but no wire earths it` | Warning | Add a screen route from an earth terminal to `cut_back` |
| `from must be {point, interface} or {terminal}` | Error | Fix the `from` form |
| `to must be {field_interface}, {terminal} or {cut_back: true}` | Error | Fix the `to` form |
| `cut_back must be true` | Error | Write `to: {cut_back: true}` |
| `to: {cut_back: true} is for cable screens` | Error | Add `cable: {tag: ..., core: screen}` to the route |
| `a screen is earthed at the panel only` | Error | A `core: screen` route must end with `to: {cut_back: true}` |
| `a screen must start on an earth terminal` | Error | Start the route on a terminal of a block with `earth: true` |
| `... has no interface ...` | Error | Use an interface listed on that IO in the template |
| `from.point is ... but controller_point is ... and they don't share ...` | Error | Start from the point's own IO, or one sharing that terminal |
| `field_interface ... not declared` | Error | Add it under `field_device.interfaces` |
| `terminals are not in terminal_blocks order` | Error | Reorder as suggested, or `--ignore-terminal-order` (then Warning) |
| `not an uncompressed draw.io file` | Error | In draw.io: File > Properties > untick Compressed, save |
| `background file not found` | Error | Fix `layout.background` or `--background` |
| `... is identical to ... drawn anyway` | Warning | Remove the copy if it isn't a real second wire |
| `... drawn as A -> B (written the other way round)` | Note | None needed; swap `from` and `to` to silence it |

## Worked example

This is the test project's first point: a 2-wire outside air sensor on UI1, with a 24 VDC supply and the common bridged to 0 V. It draws on four rows.

```yaml
schema_version: 4

controllers:
  SNC01:
    template: JCI_SNC25152
    drawing_name: SNC01 - UI Connections

layout:
  controller_origin: {x: 40, y: 80}
  point_pitch_y: 96
  point_vertical_gap: 8
  terminal_origin_x: 435
  terminal_column_spacing: 210
  field_device_x: 1228
  terminal_blocks:
    X3: {order: 1}     # 24 VDC
    X4: {order: 1}     # 24 VDC common
    X5: {order: 2}     # 24 VAC
    X6: {order: 2}     # 24 VAC common
    X7: {order: 3}     # Digital I/O
    X8: {order: 3}     # Analog I/O
    other: {order: 4}  # MSSB or other

points:
  TT12-OAT:
    controller: SNC01
    equipment: AHU04
    description: Outside Air Temperature
    controller_point:
      point: UI1
    field_device:
      label: TT12-OAT
      interfaces:
        signal: {order: 1, label: SIG}
        supply: {order: 2, label: "+"}
    wiring:
      signal:
        from: {point: UI1, interface: signal}
        via: [X8-001B]
        labels: [8-001B, 8-001B]
        to: {field_interface: signal}
      supply:
        from: {terminal: X3-001}
        via: [X8-001A]
        labels: [38-001, 8-001A]
        to: {field_interface: supply}
      common_ground:
        from: {point: UI1, interface: common}
        via: []
        labels: [X8-002]
        to: {terminal: X8-002A}
      common_ground_mk2:
        from: {terminal: X4-001}
        via: []
        labels: [48-001]
        to: {terminal: X8-002B}
```

| Row | Controller | Route | Drawn as |
| --- | --- | --- | --- |
| 1 | UI1 / 1 | `signal` | UI1 → X8-001B → SIG |
| 2 | C 1/2 / 2 | `common_ground` | C 1/2 → X8-002A |
| 3 |  | `supply` | X3-001 → X8-001A, bends up into + |
| 4 |  | `common_ground_mk2` | X4-001 → X8-002B |

`supply` would like row 2 (the + terminal), but the common already uses it, so it moves to row 3 and bends 12 px before the device. A second sensor on UI2 reuses the C 1/2 terminal and needs only its `signal` and `supply` routes.
