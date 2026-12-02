"""Validate the model shipped to the offline renderer."""

import json
from math import dist, isfinite
from struct import Struct

from rail_vehicle.bogie_viewer import ASSETS, webgl_available
from rail_vehicle.bogie_geometry import AXLE_X, AXLE_Z, WHEEL_Y
from scripts.export_bogie_webgl import serialized_mesh
from scripts.validate_bogie_glb import read_glb, validate
from rail_vehicle.bogie_model_spec import model_contract
from rail_vehicle.bogie_geometry import connection_anchors
import pytest


@pytest.mark.parametrize(("missing", "available"), [
    ({"assembly.json"}, True),
    ({"carbody.glb"}, True),
    ({"assembly-layout.json", "bogie.glb"}, True),
    ({"assembly.json", "model_contract.json"}, False),
    ({"vendor/utils/BufferGeometryUtils.js"}, False),
    ({"wheelrail-motion.js"}, False),
])
def test_viewer_availability_accepts_each_complete_offline_model(monkeypatch, missing, available):
    from pathlib import Path

    is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda p: p not in {ASSETS / name for name in missing} and is_file(p))
    assert webgl_available() is available


def test_offline_mesh_is_current_and_assembled_around_two_axles():
    assert webgl_available()
    text = (ASSETS / "assembly.json").read_text(encoding="utf-8")
    assert text == serialized_mesh()
    model = json.loads(text)
    layout = json.loads((ASSETS / "assembly-layout.json").read_text(encoding="utf-8"))
    assert layout == {k: v for k, v in model.items() if k != "mesh"}
    wheels = {tuple(group): vertices for (part, group, parent, _), vertices, _, _ in model["mesh"]
              if part == "轮对" and parent == "wheel"}
    assert set(wheels) == {(x, side) for x in AXLE_X for side in (-1, 0, 1)}
    for (x, side), vertices in wheels.items():
        if side:
            assert max(dist((vx, vz), (x, AXLE_Z)) for vx, _, vz in vertices) < .457
            assert min(side*vy for _, vy, _ in vertices) > WHEEL_Y - .12
            assert min(vz for _, _, vz in vertices) < 0  # inner flange reaches below tread
        else:
            assert min(vy for _, vy, _ in vertices) < -WHEEL_Y
            assert max(vy for _, vy, _ in vertices) > WHEEL_Y
    for _, vertices, faces, tones in model["mesh"]:
        assert all(isfinite(value) for vertex in vertices for value in vertex)
        assert len(faces) == len(tones)
        assert all(len(set(face)) == 3 and min(face) >= 0 and max(face) < len(vertices) for face in faces)
    assert sum(link[1] == "coil" for link in model["links"]) == 4


def test_blender_glb_matches_offline_contract():
    contract = model_contract()
    assert json.loads((ASSETS / "model_contract.json").read_text(encoding="utf-8")) == json.loads(json.dumps(contract))
    counts = validate(ASSETS / "bogie.glb")
    assert (counts["parts"], counts["meshes"]) == (54, 58)
    parts = contract["parts"]
    assert {p["link"] for p in parts.values() if "link" in p} == set(range(len(tuple(connection_anchors()))))
    for axle in ("a", "b"):
        pivot = parts[f"axle_{axle}"]["spin"]
        for side in ("l", "r"):
            assert parts[f"wheel_{axle}_{side}"]["spin"] == parts[f"disc_{axle}_{side}"]["spin"] == pivot
            assert "spin" not in parts[f"caliper_{axle}_{side}"]
            assert "spin" not in parts[f"axlebox_{axle}_{side}"]


def test_carbody_glb_has_metric_shell_and_underframe_with_local_resources():
    asset = ASSETS / "carbody.glb"
    document, binary, _ = read_glb(asset)
    assert document["buffers"] == [{"byteLength": len(binary)}]
    assert not document.get("images") and not document.get("animations")
    assert asset.stat().st_size < 500_000
    nodes = document["nodes"]
    [coach_id] = document["scenes"][document["scene"]]["nodes"]
    coach = nodes[coach_id]
    assert coach["name"] == "rail_carbody"
    assert coach["extras"] == {"rail_contract": 1, "rail_units": "m", "rail_half_length": 11.1}
    layers = {nodes[index]["name"]: nodes[index] for index in coach["children"]}
    assert set(layers) == {"coach_shell", "coach_underframe"}
    base_children = {nodes[index]["name"]: nodes[index] for index in layers["coach_underframe"]["children"]}
    assert set(base_children) == {"coach_underframe_mesh", "coach_underfloor_equipment"}
    [shell_mesh_id] = layers["coach_shell"]["children"]
    [equipment_mesh_id] = base_children["coach_underfloor_equipment"]["children"]
    for node, material, height_range, extent in (
        (nodes[shell_mesh_id], "glazing", (-.82, 1.374), 11),
        (base_children["coach_underframe_mesh"], "underframe_steel", (-.945, -.5775), 11),
        (nodes[equipment_mesh_id], "equipment", (-1.33, -.864), 4.9),
    ):
        assert not {"translation", "rotation", "scale", "matrix"} & node.keys()
        primitives = document["meshes"][node["mesh"]]["primitives"]
        assert material in {document["materials"][part["material"]]["name"] for part in primitives}
        positions = [document["accessors"][part["attributes"]["POSITION"]] for part in primitives]
        # glTF Y is vehicle height and -Z is vehicle lateral position.
        assert (min(pos["min"][1] for pos in positions), max(pos["max"][1] for pos in positions)) == pytest.approx(height_range)
        assert min(pos["min"][0] for pos in positions) < -extent
        assert max(pos["max"][0] for pos in positions) > extent
        assert max(pos["max"][2] for pos in positions) < 1.56


def test_truncated_glb_is_rejected(tmp_path):
    broken = tmp_path / "bogie.glb"
    broken.write_bytes((ASSETS / "bogie.glb").read_bytes()[:-16])
    with pytest.raises(ValueError, match="header"):
        validate(broken)


def _rewrite_part_vertices(target, part_name, axis, change, *, segment=None):
    source = ASSETS / "bogie.glb"
    doc, binary, _ = read_glb(source)
    raw = bytearray(source.read_bytes())
    binary_start = len(raw) - len(binary)
    part = next(node for node in doc["nodes"] if node["name"] == part_name)
    surface = next(doc["nodes"][i] for i in part["children"]
                   if doc["nodes"][i].get("extras", {}).get("rail_damper_segment") == segment)
    mesh = doc["meshes"][surface["mesh"]]
    point = Struct("<fff")
    for index in {primitive["attributes"]["POSITION"] for primitive in mesh["primitives"]}:
        accessor = doc["accessors"][index]
        view = doc["bufferViews"][accessor["bufferView"]]
        first = binary_start + view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        stride = view.get("byteStride", point.size)
        for offset in range(first, first + accessor["count"] * stride, stride):
            coordinates = list(point.unpack_from(raw, offset))
            coordinates[axis] = change(coordinates[axis])
            point.pack_into(raw, offset, *coordinates)
    # Keep node origins and the metadata bounds unchanged to catch vertex regressions.
    target.write_bytes(raw)


@pytest.mark.parametrize(("axis", "change", "message"), [
    (1, lambda value: value - .008, "Nominal tread and rail top do not align"),
    (2, lambda value: value - .030 if value > .7 else value + .030 if value < -.7 else value,
     "Wheel spin envelope intersects rail"),
])
def test_glb_wheel_track_check_uses_exported_vertices(tmp_path, axis, change, message):
    broken = tmp_path / "rail-profile.glb"
    _rewrite_part_vertices(broken, "reference_track", axis, change)
    with pytest.raises(ValueError, match=message):
        validate(broken)


@pytest.mark.parametrize(("upper", "lower"), [
    ("side_beam_l", "axlebox_a_l"),
    ("cross_members", "wheel_a_l"),
])
def test_glb_detects_frame_intrusion_only_in_a_moving_pose(tmp_path, upper, lower):
    broken = tmp_path / f"{upper}.glb"
    _rewrite_part_vertices(broken, upper, 1, lambda height: height - .12)
    with pytest.raises(ValueError, match=f"Animation clearance too small: {upper}/{lower}, 垂向振动,"):
        validate(broken)


@pytest.mark.parametrize(("segment", "axis", "change"), [
    ("rod", 0, lambda value: value + .007),  # Off-axis but still reaches both axial positions.
    # A raised floor clears the nominal rod tip at 113 mm but meets it during compression.
    ("body", 2, lambda value: -.085 if abs(value + .007) < .001 else value),
])
def test_glb_checks_sliding_damper_against_actual_bore(tmp_path, segment, axis, change):
    broken = tmp_path / f"damper-{segment}.glb"
    _rewrite_part_vertices(broken, "damper_a_l", axis, change, segment=segment)
    with pytest.raises(ValueError, match="Damper rod intersects its bore or bottom stop: damper_a_l"):
        validate(broken)
