"""Reproduce the recorded stages in Blender's visible Scripting workspace.

Open original/RailVehicle-Coach-Studio.blend. Select one STAGE at a time
in this order: frame, wheel, systems, materials. Inspect between runs.
"""
STAGE = "frame"

import bpy, math
from mathutils import Vector
STUDY=bpy.path.abspath("//../").replace("\\","/").rstrip("/")
scene=bpy.context.window.scene
body=bpy.data.objects["rail_carbody"]
front=bpy.data.objects["rail_bogie"]
rear=bpy.data.objects["rail_bogie.001"]
shell=bpy.data.objects["coach_shell"]
under=bpy.data.objects["coach_underfloor_equipment"]
frame=bpy.data.objects["coach_underframe"]
def focus(center, eye, distance):
    for area in bpy.context.window.screen.areas:
        if area.type=="VIEW_3D":
            s=area.spaces.active
            s.region_3d.view_location=center
            s.region_3d.view_rotation=Vector(eye).to_track_quat("Z","Y")
            s.region_3d.view_distance=distance
            s.region_3d.view_perspective="ORTHO"
            s.shading.type="SOLID"
            s.shading.color_type="MATERIAL"
            s.shading.light="STUDIO"
            s.shading.show_cavity=True
            s.overlay.show_overlays=False
            area.tag_redraw()
def finish(name,center,eye,distance):
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.update()
    focus(center,eye,distance)
    bpy.ops.wm.save_as_mainfile(filepath=STUDY+"/checkpoints/"+name+".blend",copy=True)
def finish_material(name,color,metal,rough,coat=0):
    mat=bpy.data.materials.get(name)
    if not mat:
        mat=bpy.data.materials.new(name)
    mat.use_nodes=True
    def convert(c):
        return c/12.92 if c < .04045 else ((c+.055)/1.055)**2.4
    rgb=tuple(convert(((color>>i)&255)/255) for i in (16,8,0))
    shader=next(n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED")
    shader.inputs["Base Color"].default_value=(*rgb,1)
    shader.inputs["Metallic"].default_value=metal
    shader.inputs["Roughness"].default_value=rough
    shader.inputs["Coat Weight"].default_value=coat
    mat.diffuse_color=(*rgb,1)
    return mat
def assign(o,parent,name,loc,material):
    o.name=name
    for old in list(o.users_collection): old.objects.unlink(o)
    parent.users_collection[0].objects.link(o)
    o.parent=parent
    o.location=loc
    o.data.materials.append(material)
    return o
def block(parent,name,loc,size,material,bevel=.02):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o=bpy.context.object
    for v in o.data.vertices:
        for i in range(3): v.co[i]*=size[i]
    assign(o,parent,name,loc,material)
    if bevel:
        mod=o.modifiers.new("Radius","BEVEL")
        mod.width=min(bevel,min(size)*.47)
        mod.segments=3
        mod.harden_normals=True
    return o
def tube(parent,name,a,b,radius,material,sides=18):
    va,vb=Vector(a),Vector(b)
    delta=vb-va
    bpy.ops.mesh.primitive_cylinder_add(vertices=sides,radius=radius,depth=delta.length)
    o=assign(bpy.context.object,parent,name,(va+vb)*.5,material)
    o.rotation_mode="QUATERNION"
    o.rotation_quaternion=delta.to_track_quat("Z","Y")
    for p in o.data.polygons: p.use_smooth=len(p.vertices)==4
    return o
def part(root, name):
    return next(n for n in root.children_recursive if n.name==name)

if bpy.app.background:
    raise RuntimeError("Open the study in visible Blender")
scene.frame_set(1)

def frame():
    def gusset(parent,name,y,width,xz,mat):
        verts=[(x,y+s*width/2,z) for s in (-1,1) for x,z in xz]
        mesh=bpy.data.meshes.new(name)
        mesh.from_pydata(verts,[],[(0,1,2),(5,4,3),(0,3,4,1),(1,4,5,2),(2,5,3,0)])
        mesh.update()
        obj=bpy.data.objects.new(name,mesh)
        scene.collection.objects.link(obj)
        assign(obj,parent,name,(0,0,0),mat)
        bevel=obj.modifiers.new("Fabrication edge","BEVEL")
        bevel.width=.006
        bevel.segments=2
    cast=bpy.data.materials["cast"]
    paint=bpy.data.materials["paint_edge"]
    cross=part(front,"cross_members")
    for s in (-1,1):
        side=part(front,"side_beam_"+("l" if s<0 else "r"))
        for x in (-.68,.68):
            gusset(side,"Spring bracket web",s*.081,.036,[(x-.16,-.054),(x+.16,-.054),(x,.101)],paint)
            tube(side,"Bracket seam",(x-.15,s*.102,-.055),(x+.15,s*.102,-.055),.0032,cast,8)
        for x in (-.45,.45):
            gusset(cross,"Cross member load-spread gusset",s*.985,.055,[(x-.17,-.044),(x+.17,-.044),(x,.075)],paint)
    finish("01-frame",(8.52,0,.93),(.61,-1.2,.98),4.3)

def wheel():
    steel=bpy.data.materials["steel"]
    cast=bpy.data.materials["cast"]
    polished=bpy.data.materials["polished"]
    for ax in ("a","b"):
        shaft=part(front,"axle_"+ax)
        for s in (-1,1):
            suffix="l" if s<0 else "r"
            carrier=part(front,"axlebox_"+ax+"_"+suffix)
            wheel=part(front,"wheel_"+ax+"_"+suffix)
            tube(shaft,"Axle end machined seat",(0,s*1.11,0),(0,s*1.15,0),.077,steel,24)
            tube(wheel,"Wheel hub axial shoulder",(0,s*.098,0),(0,s*.120,0),.128,polished,32)
            for x in (-.113,.114):
                block(carrier,"Load-bearing lug",(x,s*.059,.078),(.063,.057,.095),cast,.009)
            tube(carrier,"Bearing cap service plug",(.021,s*.168,.026),(.021,s*.176,.026),.016,steel,6)
    finish("02-running-gear",(9.52,-.82,.59),(.91,-1.25,.37),3.30)

def systems():
    steel=bpy.data.materials["steel"]
    paint=bpy.data.materials["paint_edge"]
    cast=bpy.data.materials["cast"]
    rubber=bpy.data.materials["rubber"]
    bronze=bpy.data.materials["bronze"]
    for s in (-1,1):
        side="l" if s<0 else "r"
        air=part(front,"air_spring_"+side)
        for x in (-.095,.095):
            block(air,"Air plate return lug",(x,s*.178,.272),(.061,.058,.028),steel,.008)
        tube(air,"Bellows fitting guard",(0,s*.161,.026),(0,s*.195,.026),.020,cast,14)
        for ax in ("a","b"):
            seat=part(front,"spring_seat_upper_"+ax+"_"+side)
            block(seat,"Upper spring lug",(.064,0,-.011),(.073,.125,.029),paint,.007)
            holder=part(front,"caliper_"+ax+"_"+side)
            block(holder,"Caliper reinforcement",(-.041,s*.035,.081),(.058,.047,.038),bronze,.007)
            tube(holder,"Caliper boss stud",(-.043,s*.022,.092),(-.043,s*.022,.108),.011,steel,6)
    for i,ax in enumerate(("a","b")):
        motor=part(front,"motor_"+ax)
        sign=1-2*i
        block(motor,"Traction bracket side web",(sign*.155,-.243,.129),(.15,.066,.089),paint,.012)
        gearbox=part(front,"gearbox_"+ax)
        tube(gearbox,"Gearcase service boss",(0,.113,.068),(0,.149,.068),.025,cast,14)
        coupling=part(front,"coupling_"+ax)
        tube(coupling,"Elastomer coupling collar",(0,.071,0),(0,.084,0),.064,rubber,20)
    finish("03-suspension-brake-drive",(8.05,-.1,.77),(-.78,-1.35,.65),3.80)

def materials():
    import bmesh
    prefixes=("Spring bracket web","Bracket seam","Cross member load-spread","Axle end machined seat",
              "Wheel hub axial shoulder","Load-bearing lug","Bearing cap service plug","Air plate return lug",
              "Bellows fitting guard","Upper spring lug","Caliper reinforcement","Caliper boss stud",
              "Traction bracket side web","Gearcase service boss","Elastomer coupling collar")
    rear_map={o.get("rail_part"):o for o in rear.children_recursive if o.get("rail_part")}
    count=0
    for o in list(front.children_recursive):
        if o.type!="MESH" or not o.name.startswith(prefixes): continue
        mesh=bmesh.new()
        mesh.from_mesh(o.data)
        bmesh.ops.recalc_face_normals(mesh,faces=list(mesh.faces))
        mesh.to_mesh(o.data)
        mesh.free()
        clone=o.copy()
        rear.users_collection[0].objects.link(clone)
        clone.parent=rear_map[o.parent["rail_part"]]
        clone.matrix_parent_inverse=o.matrix_parent_inverse.copy()
        clone.matrix_basis=o.matrix_basis.copy()
        clone.hide_set(True)
        count+=1
    finish_material("cast",0x464E52,.72,.54)
    finish_material("motor",0x426761,.32,.40,.12)
    finish_material("bronze",0x79634C,.67,.37)
    finish("04-material-and-cleanup",(8.5,0,.63),(.9,-1.4,.68),4.75)
    print("Recalculated added components' face normals and linked rear counterparts:",count)

{"frame": frame, "wheel": wheel, "systems": systems, "materials": materials}[STAGE]()
