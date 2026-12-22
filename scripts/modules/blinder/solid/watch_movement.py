# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mechanical watch movement built from the solid-modeling stack, in millimeters."""

from __future__ import annotations

from typing import Any

from . import store
from .assembly import mate
from .boolean import boolean
from .fasteners import fastener
from .features import feature
from .finish import finish
from .gears import gear
from .patterns import pattern
from .sketch import sketch
from . import create

PLATE_RADIUS_MM = 15.0
PLATE_HEIGHT_MM = 1.6
BRIDGE_Z_MM = 2.15
BRIDGE_HEIGHT_MM = 0.70
BRIDGE_TOP_MM = BRIDGE_Z_MM + BRIDGE_HEIGHT_MM
CENTER_DISTANCE_MM = 6.0

WHEEL_XY = (0.0, 0.0)
PINION_XY = (6.0, 0.0)
ESCAPE_XY = (0.0, -11.7)
PALLET_XY = (0.0, -6.8)
BALANCE_XY = (-8.8, 6.2)
SCREW_A_XY = (-2.6, 1.55)
SCREW_B_XY = (-2.6, -1.55)

MOVEMENT_NAMES = (
    "Mainplate",
    "Bridge",
    "PlateJewelC",
    "PlateJewelP",
    "PlateJewelE",
    "PlateJewelK",
    "PlateJewelB",
    "BridgeJewelC",
    "BridgeJewelP",
    "Wheel",
    "Pinion",
    "Escape",
    "Pallet",
    "Balance",
    "Hairspring",
    "ScrewA",
    "ScrewB",
)

MATERIAL_GROUPS = {
    "rhodium": ("Mainplate", "Bridge"),
    "gold": ("Wheel", "Pinion", "Escape", "Pallet", "Balance", "Hairspring"),
    "ruby": (
        "PlateJewelC",
        "PlateJewelP",
        "PlateJewelE",
        "PlateJewelK",
        "PlateJewelB",
        "BridgeJewelC",
        "BridgeJewelP",
    ),
    "blued": ("ScrewA", "ScrewB"),
}


def build_watch_movement() -> dict[str, Any]:
    """Create the pocketed plate, anglage bridge, jewels, train, balance, and screws."""
    _mainplate()
    anglage_edges = _bridge()
    _plate_jewels()
    _bridge_jewels()
    pinion = _gear_train()
    _balance()
    _screws()
    _drop_construction()
    missing = [name for name in MOVEMENT_NAMES if name not in store.names()]
    if missing:
        raise RuntimeError(f"watch movement is missing solids: {missing}")
    return {
        "names": list(MOVEMENT_NAMES),
        "center_distance_mm": float(pinion["mate"]["center_distance_mm"]),
        "anglage_edges": anglage_edges,
        "units": "mm",
    }


def _mainplate() -> None:
    sketch(
        "create",
        name="PlateSketch",
        plane="XY",
        profile={"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": PLATE_RADIUS_MM},
    )
    feature("extrude", name="Mainplate", sketch="PlateSketch", distance_mm=PLATE_HEIGHT_MM)
    sketch(
        "create",
        name="Pocket",
        plane="XY",
        origin_mm=[0.0, 0.0, PLATE_HEIGHT_MM],
        profile={"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": 4.0},
    )
    feature("pocket", name="Mainplate", sketch="Pocket", target="Mainplate", depth_mm=0.45)
    bores = (
        ("BoreCenter", 0.55, WHEEL_XY),
        ("BorePinion", 0.45, PINION_XY),
        ("BoreEscape", 0.40, ESCAPE_XY),
        ("BorePallet", 0.40, PALLET_XY),
        ("BoreBalance", 0.40, BALANCE_XY),
    )
    for name, radius, xy in bores:
        create(name, "cylinder", radius_mm=radius, height_mm=2.2, origin_mm=[xy[0], xy[1], -0.2])
    boolean("cut", name="Mainplate", tools=[item[0] for item in bores], keep_tools=False)


def _bridge() -> int:
    sketch(
        "create",
        name="BridgeSketch",
        plane="XY",
        origin_mm=[1.6, 0.0, BRIDGE_Z_MM],
        profile={
            "kind": "polygon",
            "points_mm": [
                [-5.6, -2.2], [5.4, -2.2], [6.2, -1.4], [6.2, 1.4],
                [5.4, 2.2], [-5.6, 2.2], [-6.2, 1.4], [-6.2, -1.4],
            ],
        },
    )
    feature("extrude", name="Bridge", sketch="BridgeSketch", distance_mm=BRIDGE_HEIGHT_MM)
    anglage = finish(
        "chamfer",
        name="Bridge",
        selector="top",
        distance_mm=0.12,
        angle_deg=45.0,
    )
    create(
        "HoleSeed",
        "cylinder",
        radius_mm=0.36,
        height_mm=1.4,
        origin_mm=[SCREW_A_XY[0], SCREW_A_XY[1], BRIDGE_Z_MM - 0.2],
    )
    pattern(
        "linear",
        name="ScrewHoles",
        source="HoleSeed",
        count=2,
        direction=[0.0, -1.0, 0.0],
        spacing_mm=3.1,
        fuse=False,
    )
    boolean("cut", name="Bridge", tools=["ScrewHoles_1", "ScrewHoles_2"], keep_tools=False)
    create(
        "BridgeBoreC",
        "cylinder",
        radius_mm=0.55,
        height_mm=1.4,
        origin_mm=[WHEEL_XY[0], WHEEL_XY[1], BRIDGE_Z_MM - 0.2],
    )
    create(
        "BridgeBoreP",
        "cylinder",
        radius_mm=0.45,
        height_mm=1.4,
        origin_mm=[PINION_XY[0], PINION_XY[1], BRIDGE_Z_MM - 0.2],
    )
    boolean("cut", name="Bridge", tools=["BridgeBoreC", "BridgeBoreP"], keep_tools=False)
    return int(anglage["matched_edges"])


def _plate_jewels() -> None:
    seats = (
        ("Center", WHEEL_XY, 0.55),
        ("Pinion", PINION_XY, 0.45),
        ("Escape", ESCAPE_XY, 0.40),
        ("Pallet", PALLET_XY, 0.40),
        ("Balance", BALANCE_XY, 0.40),
    )
    for tag, xy, radius in seats:
        mate(
            "define",
            name="Mainplate",
            datum=f"{tag}Axis",
            datum_kind="axis",
            origin_mm=[xy[0], xy[1], 0.0],
            direction=[0.0, 0.0, 1.0],
        )
        mate(
            "define",
            name="Mainplate",
            datum=f"{tag}Seat",
            datum_kind="shoulder",
            origin_mm=[xy[0], xy[1], PLATE_HEIGHT_MM],
            normal=[0.0, 0.0, 1.0],
            radius_mm=radius,
        )
    mate(
        "define",
        name="Mainplate",
        datum="Top",
        datum_kind="plane",
        origin_mm=[0.0, 0.0, PLATE_HEIGHT_MM],
        normal=[0.0, 0.0, 1.0],
    )
    jewels = (
        ("PlateJewelC", 0.50, 0.12, "Center"),
        ("PlateJewelP", 0.40, 0.10, "Pinion"),
        ("PlateJewelE", 0.35, 0.09, "Escape"),
        ("PlateJewelK", 0.35, 0.08, "Pallet"),
        ("PlateJewelB", 0.35, 0.09, "Balance"),
    )
    for name, outer, bore, tag in jewels:
        _jewel(name, outer, bore, 0.32)
        _seat_jewel(name, "Mainplate", f"{tag}Axis", f"{tag}Seat")


def _bridge_jewels() -> None:
    for tag, xy, radius in (("Center", WHEEL_XY, 0.55), ("Pinion", PINION_XY, 0.45)):
        mate(
            "define",
            name="Bridge",
            datum=f"{tag}Axis",
            datum_kind="axis",
            origin_mm=[xy[0], xy[1], BRIDGE_Z_MM],
            direction=[0.0, 0.0, 1.0],
        )
        mate(
            "define",
            name="Bridge",
            datum=f"{tag}Seat",
            datum_kind="shoulder",
            origin_mm=[xy[0], xy[1], BRIDGE_TOP_MM],
            normal=[0.0, 0.0, 1.0],
            radius_mm=radius,
        )
    _jewel("BridgeJewelC", 0.50, 0.12, 0.28)
    _jewel("BridgeJewelP", 0.40, 0.10, 0.28)
    _seat_jewel("BridgeJewelC", "Bridge", "CenterAxis", "CenterSeat")
    _seat_jewel("BridgeJewelP", "Bridge", "PinionAxis", "PinionSeat")


def _gear_train() -> dict[str, Any]:
    gear(
        "involute",
        name="Wheel",
        teeth=48,
        module_mm=0.2,
        thickness_mm=0.32,
        bore_radius_mm=0.35,
        spokes=5,
        rim_width_mm=0.30,
        hub_radius_mm=0.70,
        mate_teeth=12,
    )
    mate("coaxial", name="Wheel", target="PlateJewelC", moving_datum="pitch_axis", target_datum="axis")
    mate(
        "flush",
        name="Wheel",
        target="Mainplate",
        moving_datum="bottom_plane",
        target_datum="Top",
        offset_mm=0.12,
    )
    gear(
        "involute",
        name="Pinion",
        teeth=12,
        module_mm=0.2,
        thickness_mm=0.32,
        bore_radius_mm=0.22,
        mate_teeth=48,
    )
    pinion = mate("pitch_tangent", name="Pinion", target="Wheel", angle_deg=0.0)
    gear(
        "escape_wheel",
        name="Escape",
        teeth=15,
        outer_radius_mm=2.0,
        thickness_mm=0.25,
        bore_radius_mm=0.20,
        spokes=5,
    )
    mate("coaxial", name="Escape", target="PlateJewelE", moving_datum="pitch_axis", target_datum="axis")
    mate(
        "flush",
        name="Escape",
        target="Mainplate",
        moving_datum="bottom_plane",
        target_datum="Top",
        offset_mm=0.18,
    )
    gear("pallet_fork", name="Pallet", thickness_mm=0.22, bore_radius_mm=0.12, center_to_escape_mm=3.0)
    mate(
        "coaxial",
        name="Pallet",
        target="PlateJewelK",
        moving_datum="axis",
        target_datum="axis",
        spin_deg=-90.0,
    )
    mate(
        "flush",
        name="Pallet",
        target="Mainplate",
        moving_datum="bottom_plane",
        target_datum="Top",
        offset_mm=0.22,
    )
    return pinion


def _balance() -> None:
    bx, by = BALANCE_XY
    create("BalanceHub", "cylinder", radius_mm=0.42, height_mm=0.28, origin_mm=[bx, by, 1.78])
    create("BalanceRim", "cylinder", radius_mm=2.15, height_mm=0.28, origin_mm=[bx, by, 1.78])
    create("BalanceCut", "cylinder", radius_mm=1.78, height_mm=0.50, origin_mm=[bx, by, 1.68])
    boolean("cut", name="BalanceRim", tool="BalanceCut", keep_tools=False)
    create("SpokeX", "box", size_mm=[3.6, 0.28, 0.28], origin_mm=[bx - 1.8, by - 0.14, 1.78])
    create("SpokeY", "box", size_mm=[0.28, 3.6, 0.28], origin_mm=[bx - 0.14, by - 1.8, 1.78])
    boolean(
        "union",
        name="BalanceHub",
        tools=["BalanceRim", "SpokeX", "SpokeY"],
        output_name="Balance",
        keep_tools=False,
    )
    sketch(
        "create",
        name="Ribbon",
        plane="XY",
        profile={"kind": "rectangle", "width_mm": 0.08, "height_mm": 0.22},
    )
    feature(
        "sweep",
        name="Hairspring",
        sketch="Ribbon",
        spine="spiral",
        inner_radius_mm=0.55,
        outer_radius_mm=1.55,
        turns=3.0,
        plane="XY",
        origin_mm=[bx, by, 2.28],
        mode="fixed_binormal",
    )


def _screws() -> None:
    for tag, xy in (("ScrewA", SCREW_A_XY), ("ScrewB", SCREW_B_XY)):
        mate(
            "define",
            name="Bridge",
            datum=f"{tag}Axis",
            datum_kind="axis",
            origin_mm=[xy[0], xy[1], BRIDGE_Z_MM],
            direction=[0.0, 0.0, 1.0],
        )
        mate(
            "define",
            name="Bridge",
            datum=f"{tag}Seat",
            datum_kind="plane",
            origin_mm=[xy[0], xy[1], BRIDGE_TOP_MM],
            normal=[0.0, 0.0, 1.0],
        )
        fastener(
            "slotted_screw",
            name=tag,
            head_radius_mm=0.52,
            head_height_mm=0.22,
            shank_radius_mm=0.28,
            shank_length_mm=0.50,
            slot_width_mm=0.12,
            slot_depth_mm=0.10,
            head_chamfer_mm=0.03,
            tip_chamfer_mm=0.03,
        )
        mate("coaxial", name=tag, target="Bridge", moving_datum="axis", target_datum=f"{tag}Axis")
        mate("flush", name=tag, target="Bridge", moving_datum="seat_plane", target_datum=f"{tag}Seat")


def _jewel(name: str, outer: float, bore: float, height: float) -> None:
    fastener(
        "jewel_bearing",
        name=name,
        outer_radius_mm=outer,
        bore_radius_mm=bore,
        height_mm=height,
        oil_sink_radius_mm=(outer + bore) * 0.55,
        oil_sink_depth_mm=min(0.06, height * 0.3),
    )


def _seat_jewel(name: str, host: str, axis: str, seat: str) -> None:
    mate("coaxial", name=name, target=host, moving_datum="shoulder", target_datum=axis)
    mate("flush", name=name, target=host, moving_datum="shoulder", target_datum=seat, flip=True)


def _drop_construction() -> None:
    for name in ("HoleSeed", "ScrewHoles", "BalanceHub"):
        if name in store.names():
            store.delete(name)
