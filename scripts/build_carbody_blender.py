"""Build the generic passenger coach shell and underframe with Blender 4.5 LTS."""

from argparse import ArgumentParser
from math import pi
from pathlib import Path
import sys

import bpy


OUTPUT = Path(__file__).resolve().parents[1] / "rail_vehicle/assets/bogie_viewer/carbody.glb"
HALF_LENGTH = 11.1
HALF_WIDTH = 1.46

FINISHES = {
    "body_paint": (0xA0B5C3, .24, .32),
    "beltrail": (0x244F6B, .18, .35),
    "roof_metal": (0x6C8395, .44, .40),
    "trim": (0x417D8C, .25, .38),
    "door_paint": (0x809BAA, .24, .39),
    "glazing": (0x16313F, .46, .18),
    "gasket": (0x192731, .01, .82),
    "underframe_steel": (0x374856, .51, .53),
    "equipment": (0x546878, .48, .48),
    "machined_edge": (0x96ACB8, .72, .35),
}


def linear(channel):
    value = channel / 255
    return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4


def make_materials():
    materials = {}
    for name, (colour, metallic, roughness) in FINISHES.items():
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        shader = material.node_tree.nodes.get("Principled BSDF")
        rgb = tuple(linear((colour >> shift) & 255) for shift in (16, 8, 0))
        shader.inputs["Base Color"].default_value = (*rgb, 1)
        shader.inputs["Metallic"].default_value = metallic
        shader.inputs["Roughness"].default_value = roughness
        materials[name] = material
    return materials


class Coach:
    def __init__(self):
        self.materials = make_materials()
        self.root = self.group("rail_carbody")
        self.root["rail_contract"] = 1
        self.root["rail_units"] = "m"
        self.root["rail_half_length"] = HALF_LENGTH
        self.shell = self.group("coach_shell", self.root)
        self.base = self.group("coach_underframe", self.root)
        self.underfloor = self.group("coach_underfloor_equipment", self.base)

    @staticmethod
    def group(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        bpy.context.collection.objects.link(obj)
        obj.parent = parent
        return obj

    def part(self, obj, root, name, finish):
        obj.name = name
        obj.parent = root
        obj.data.materials.append(self.materials[finish])
        return obj

    def box(self, root, name, at, size, finish, bevel=.035):
        bpy.ops.mesh.primitive_cube_add(size=1, location=at)
        obj = bpy.context.object
        obj.scale = size
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        if bevel:
            modifier = obj.modifiers.new("Machined edge", "BEVEL")
            modifier.width = min(bevel, min(size) * .45)
            modifier.segments = 2 if bevel >= .035 else 1
            modifier.harden_normals = True
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        return self.part(obj, root, name, finish)

    def jacket(self):
        # X forward, Y left, Z up, in metres at the sprung body's existing pivot.
        # The flat waist meets a rounded shoulder and shallow transverse crown.
        quarter = [(1.32, -.82), (1.42, -.62), (HALF_WIDTH, -.27), (HALF_WIDTH, .69),
                   (1.435, .82), (1.36, .96), (1.22, 1.065), (.98, 1.127), (.56, 1.166)]
        contour = quarter + [(0, 1.179)] + [(-y, z) for y, z in reversed(quarter)]
        stations = [(-HALF_LENGTH, .918, .93), (-10.94, .968, .974), (-10.58, 1, 1),
                    (10.58, 1, 1), (10.94, .968, .974), (HALF_LENGTH, .918, .93)]
        vertices = [(x, y * width, z * zscale if z > 0 else z)
                    for x, width, zscale in stations for y, z in contour]
        count = len(contour)
        faces = [tuple(reversed(range(count)))]
        for i in range(len(stations) - 1):
            for j in range(count):
                a = i * count + j
                b = i * count + (j + 1) % count
                faces.append((a, b, b + count, a + count))
        start = len(vertices) - count
        faces.append(tuple(range(start, start + count)))
        mesh = bpy.data.meshes.new("crowned_profile")
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        obj = bpy.data.objects.new("lofted_coach_envelope", mesh)
        bpy.context.collection.objects.link(obj)
        self.part(obj, self.shell, "lofted_coach_envelope", "body_paint")
        mesh.materials.append(self.materials["roof_metal"])
        mesh.materials.append(self.materials["beltrail"])
        for face in mesh.polygons[1:-1]:
            j = (face.index - 1) % count
            z = (contour[j][1] + contour[(j + 1) % count][1]) / 2
            face.material_index = 1 if z > .88 else 2 if z < -.36 else 0
            face.use_smooth = .75 < z

    def glazing_and_doors(self):
        for side in [-1, 1]:
            for i in range(8):
                x = (i - 3.5) * 1.99
                self.box(self.shell, "window_seal", (x, side * 1.463, .423),
                         (1.49, .036, .517), "gasket", .060)
                self.box(self.shell, "flush_glazing", (x, side * 1.484, .423),
                         (1.399, .018, .426), "glazing", .050)
            self.box(self.shell, "waist_trim", (0, side * 1.467, -.122),
                     (21.10, .019, .092), "trim", .016)
            for end in [-1, 1]:
                x = end * 9.38
                self.box(self.shell, "recessed_door_surround", (x, side * 1.464, .094),
                         (1.22, .047, 1.35), "gasket")
                for leaf in [-1, 1]:
                    xc = x + leaf * .29
                    self.box(self.shell, "sliding_leaf", (xc, side * 1.488, .094),
                             (.55, .024, 1.29), "door_paint")
                    self.box(self.shell, "door_lite", (xc, side * 1.505, .389),
                             (.294, .023, .448), "glazing")
                self.box(self.base, "vestibule_step", (x, side * 1.405, -.615),
                         (1.27, .29, .075), "machined_edge")

        for end in [-1, 1]:
            self.box(self.shell, "gangway_bellows", (end * 11.12, 0, .03),
                     (.21, 1.28, 1.45), "gasket", .075)
            self.box(self.shell, "gangway_end_frame", (end * 11.235, 0, .03),
                     (.055, 1.07, 1.30), "equipment")
            self.box(self.shell, "interior_end_door", (end * 11.264, 0, .025),
                     (.02, .89, 1.15), "beltrail")
            self.box(self.shell, "gangway_window", (end * 11.28, 0, .36),
                     (.02, .43, .40), "glazing")
            self.box(self.base, "coupler_shank", (end * 11.18, 0, -.84),
                     (.70, .18, .18), "underframe_steel")
            self.box(self.base, "coupler_head", (end * 11.50, 0, -.84),
                     (.23, .37, .21), "equipment", .04)

    def equipment(self):
        for station in [-5.28, 5.28]:
            self.box(self.shell, "hvac_mount", (station, 0, 1.164), (2.54, 1.44, .14), "beltrail", .05)
            self.box(self.shell, "hvac_fairing", (station, 0, 1.268), (2.41, 1.34, .19), "roof_metal", .077)
            for i in range(10):
                x = station + (i - 4.5) * .167
                self.box(self.shell, "hvac_intake", (x, 0, 1.366), (.074, .86, .016), "gasket", .006)
        for side in [-1, 1]:
            self.box(self.base, "underframe_longitudinal_sill", (0, side * 1.25, -.815),
                     (21.75, .16, .2), "underframe_steel")
            for x in [-3.85, 3.85]:
                self.box(self.underfloor, "equipment_support", (x, side * .69, -.934),
                         (2.42, 1.12, .14), "underframe_steel")
                self.box(self.underfloor, "equipment_cabinet", (x, side * .72, -1.103),
                         (2.19, 1.09, .38), "equipment", .05)
                for i in range(7):
                    self.box(self.underfloor, "cabinet_vent", (x + (i - 3) * .16, side * 1.27, -1.11),
                             (.106, .025, .12), "gasket", .008)
        bpy.ops.mesh.primitive_cylinder_add(vertices=28, radius=.22, depth=1.40,
                                           end_fill_type="NGON", location=(0, 0, -1.11),
                                           rotation=(0, pi / 2, 0))
        tank = self.part(bpy.context.object, self.underfloor, "air_reservoir", "equipment")
        for face in tank.data.polygons:
            face.use_smooth = len(face.vertices) == 4

    def merge_draws(self, group):
        # Preserve mesh/material boundaries only where the viewer needs them.
        meshes = [child for child in group.children if child.type == "MESH"]
        name = group.name + "_mesh"
        merged = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        bpy.context.collection.objects.link(merged)
        merged.parent = group
        bpy.ops.object.select_all(action="DESELECT")
        for mesh in (*meshes, merged):
            mesh.select_set(True)
        bpy.context.view_layer.objects.active = merged
        bpy.ops.object.join()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--blend", type=Path, help="Save the editable scene before export batching")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.context.scene.unit_settings.system = "METRIC"
    coach = Coach()
    coach.jacket()
    coach.glazing_and_doors()
    coach.equipment()
    if args.blend:
        bpy.ops.wm.save_as_mainfile(filepath=str(args.blend.resolve()))
    for group in (coach.shell, coach.base, coach.underfloor):
        coach.merge_draws(group)
    result = bpy.ops.export_scene.gltf(filepath=str(args.output.resolve()), export_format="GLB",
                                       export_yup=True, export_extras=True, export_animations=False,
                                       export_texcoords=False, export_normals=True)
    if result != {"FINISHED"}:
        raise RuntimeError(f"GLB export failed: {result}")


if __name__ == "__main__":
    main()
