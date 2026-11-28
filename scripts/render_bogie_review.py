"""Render reproducible orthographic geometry reviews from the actual delivered GLB."""
import argparse
from pathlib import Path
import sys

import bpy
from mathutils import Vector


def area(location, target, energy, size):
    data = bpy.data.lights.new("Surface inspection softbox", "AREA")
    data.energy, data.shape, data.size = energy, "DISK", size
    lamp = bpy.data.objects.new(data.name, data)
    bpy.context.collection.objects.link(lamp)
    lamp.location = location
    lamp.rotation_euler = (Vector(target)-lamp.location).to_track_quat("-Z","Y").to_euler()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asset", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    args.output.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(args.asset.resolve()))
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 10
    scene.cycles.use_denoising = True
    scene.render.threads_mode, scene.render.threads = "FIXED", 2
    scene.render.resolution_x, scene.render.resolution_y = 960, 640
    scene.render.resolution_percentage = 100
    world = bpy.data.worlds.new("Review studio")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (.32,.36,.42,1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = .65
    scene.world = world
    area((2,-5,7),(0,0,.6),950,5)
    area((-4,2,4),(0,0,.6),750,4)
    area((3,3,5),(0,0,.6),650,4)
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0,0,-.35))
    floor = bpy.data.materials.new("Review surface")
    floor.diffuse_color = (.07,.092,.12,1)
    bpy.context.object.data.materials.append(floor)
    camera = bpy.data.cameras.new("Orthographic review")
    camera.type = "ORTHO"
    scene.camera = bpy.data.objects.new("Inspection camera", camera)
    bpy.context.collection.objects.link(scene.camera)
    def render(name, target, offset, span):
        camera.ortho_scale = span
        scene.camera.location = Vector(target)+Vector(offset)
        scene.camera.rotation_euler = (-Vector(offset)).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath = str((args.output/(name+".png")).resolve())
        bpy.ops.render.render(write_still=True)
    render("bogie",(0,0,.59),(5,-6.8,3.8),5.8)
    render("primary",(-1.30,-1.17,.73),(-1.2,-3,.65),1.22)
    render("secondary",(0,-1.16,1.32),(.9,-3.5,1.15),1.35)
    render("wheel",(-1.3,-.88,.16),(-3,-2.2,.6),1.26)


if __name__ == "__main__":
    main()
