"""Export the staged bogie from the editable study open in visible Blender."""
import bpy

if bpy.app.background:
    raise RuntimeError("Open the study in visible Blender")
STUDY = bpy.path.abspath("//").replace("\\", "/").rstrip("/")
front = bpy.data.objects["rail_bogie"]
scene = bpy.context.window.scene
scene.frame_set(1)
bpy.context.view_layer.update()
def export_one(asset, stem):
    live_scene=bpy.context.window.scene
    export_scene=bpy.data.scenes.new("GLB staging")
    visible=[]
    for n in [asset,*asset.children_recursive]:
        p=n
        include=True
        while p and p!=asset:
            if p.name.startswith("Bogie interfaces"): include=False
            p=p.parent
        if include: visible.append(n)
    names=[(o,o.name) for o in visible]
    duplicates={}
    bpy.context.window.scene=export_scene
    try:
        for o,name in names:
            o.name="LIVE · "+name
        for o,name in names:
            dupe=o.copy()
            dupe.animation_data_clear()
            if o.type=="MESH": dupe.data=o.data.copy()
            dupe.name=name
            export_scene.collection.objects.link(dupe)
            dupe.parent=duplicates.get(o.parent)
            dupe.matrix_parent_inverse=o.matrix_parent_inverse.copy()
            dupe.matrix_basis=o.matrix_basis.copy()
            dupe.hide_viewport=False
            dupe.hide_render=False
            dupe.hide_set(False)
            duplicates[o]=dupe
        staged_root=duplicates[asset]
        staged_root.location=(0,0,0)
        staged_root.rotation_euler=(0,0,0)
        bpy.context.view_layer.update()
        ordered=list(staged_root.children_recursive)
        ordered.reverse()
        for parent in ordered:
            surfaces=[o for o in parent.children if o.type=="MESH"]
            if any(o.get("rail_damper_segment") for o in surfaces): continue
            if parent.type=="MESH" and surfaces:
                active=parent
                targets=[active,*surfaces]
            elif parent.type=="EMPTY" and len(surfaces)>1:
                active=surfaces[0]
                for surface in surfaces:
                    if surface.name.endswith(("_mesh","_surface")): active=surface; break
                targets=surfaces
            else: continue
            bpy.ops.object.select_all(action="DESELECT")
            for obj in targets:
                for mod in list(obj.modifiers):
                    bpy.context.view_layer.objects.active=obj
                    bpy.ops.object.modifier_apply(modifier=mod.name)
                obj.select_set(True)
            bpy.context.view_layer.objects.active=active
            bpy.ops.object.join()
        r=bpy.ops.export_scene.gltf(filepath=STUDY+"/export/"+stem+".glb",
                                   export_format="GLB",export_yup=True,export_extras=True,
                                   export_animations=False,export_texcoords=False,export_normals=True,
                                   export_apply=True,use_active_scene=True)
        if "FINISHED" not in r: raise RuntimeError("GLB export did not finish")
        print(stem,"maps",len([o for o in staged_root.children_recursive if o.get("rail_part")]))
    finally:
        for o in list(export_scene.objects):
            bpy.data.objects.remove(o,do_unlink=True)
        bpy.context.window.scene=live_scene
        bpy.data.scenes.remove(export_scene)
        for o,name in names:
            o.name=name
if __name__ == "__main__":
    export_one(front,"bogie")
