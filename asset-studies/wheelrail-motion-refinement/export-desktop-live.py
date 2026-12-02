"""Build a web GLB with the validated desktop interfaces and the study details."""

import bpy
from pathlib import Path
from runpy import run_path

if bpy.app.background:
    raise RuntimeError("Open RailVehicle-WheelRail.blend in visible Blender")

study = Path(bpy.path.abspath("//"))
export_one = run_path(str(study / "export-bogie-live.py"))["export_one"]
source = bpy.data.objects["rail_bogie"]
names = [(item, item.name) for item in [source, *source.children_recursive]]
before = set(bpy.data.objects)
materials = {material.name: material for material in bpy.data.materials}
prefixes = (
    "Spring bracket web", "Bracket seam", "Cross member load-spread", "Axle end machined seat",
    "Wheel hub axial shoulder", "Load-bearing lug", "Bearing cap service plug", "Air plate return lug",
    "Bellows fitting guard", "Upper spring lug", "Caliper reinforcement", "Caliper boss stud",
    "Traction bracket side web", "Gearcase service boss", "Elastomer coupling collar",
)
try:
    for item, name in names:
        item.name = "Study · " + name
    bpy.ops.import_scene.gltf(filepath=str(study / "original" / "desktop-bogie.glb"))
    incoming = set(bpy.data.objects) - before
    desktop = next(item for item in incoming if item.name == "rail_bogie")
    parts = {item["rail_part"]: item for item in desktop.children_recursive if item.get("rail_part")}
    for part_id, part in parts.items():
        for mesh in (item for item in part.children if item.type == "MESH"):
            for slot in mesh.material_slots:
                if slot.material is None:
                    continue
                base = slot.material.name.rsplit(".", 1)[0]
                if base in materials:
                    slot.material = materials[base]
            # Release the budget on non-contact, non-interface meshes only.
            if part_id.startswith(("coil_", "motor_", "gearbox_", "caliper_", "disc_")):
                mod = mesh.modifiers.new("Desktop mesh budget", "DECIMATE")
                mod.ratio = .55
    for item, name in names:
        if item.type != "MESH" or not name.startswith(prefixes):
            continue
        parent = parts[item.parent["rail_part"]]
        detail = item.copy()
        detail.data = item.data.copy()
        bpy.context.scene.collection.objects.link(detail)
        detail.parent = parent
        detail.matrix_parent_inverse = item.matrix_parent_inverse.copy()
        detail.matrix_basis = item.matrix_basis.copy()
        detail.hide_set(False)
        for modifier in detail.modifiers:
            if modifier.type == "BEVEL":
                modifier.segments = 2
    export_one(desktop, "bogie-desktop")
finally:
    for item in set(bpy.data.objects) - before:
        bpy.data.objects.remove(item, do_unlink=True)
    for item, name in names:
        item.name = name
