"""Render one 3D parallax shot in Blender (headless).

  blender -b -P tools/shot_render.py -- SHOT [--frames 1,75,150] [--samples 24]
                                         [--engine cycles|eevee] [--scale 1.0]
                                         [--out work/shots/SHOT]

Geometry: a 400x700 grid on the far plane (z = -far) of a reference camera at
the origin. A Displace modifier in RGB->XYZ mode moves every vertex toward the
reference camera ALONG ITS OWN VIEW RAY by an amount derived from the depth
map. Because vertices stay on their rays, the reference pose reproduces the
source image exactly and the plane's own UVs are already the correct
projection; any camera move then shows true parallax. The modifier strength
is the per-image depth strength (nearest point at (1-strength) * far).
"""
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from topic import FPS, IMAGES, SEGMENTS, SHOTS, WHIPS  # noqa: E402

PAD = 0.15
K_INV = 3.0          # inverse-depth curvature: disparity -> distance
GRID = (400, 700)


def args():
    a = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    o = dict(shot=int(a[0]), frames=None, samples=24, engine="cycles", scale=1.0, out=None)
    i = 1
    while i < len(a):
        k = a[i].lstrip("-")
        o[k] = a[i + 1]
        i += 2
    o["samples"] = int(o["samples"])
    o["scale"] = float(o["scale"])
    return o


def fnorm(d):
    """normalised fraction of the way toward the camera for disparity d."""
    return (1 - 1 / (1 + K_INV * d)) / (1 - 1 / (1 + K_INV))


def load_np(path, colorspace):
    img = bpy.data.images.load(path)
    img.colorspace_settings.name = colorspace
    w, h = img.size
    buf = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(buf)
    return img, buf.reshape(h, w, 4)  # rows bottom-up


def make_relief(name, wd, color_file, depth_file, far, hx, hy, strength, alpha):
    """grid on the far plane + RGB->XYZ Displace along each vertex's view ray."""
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=GRID[0], y_subdivisions=GRID[1], size=2,
                                    calc_uvs=True, location=(0, 0, 0))
    ob = bpy.context.active_object
    ob.name = name
    me = ob.data
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    co[:, 0] *= hx
    co[:, 1] *= hy
    co[:, 2] = -far
    me.vertices.foreach_set("co", co.ravel())
    me.update()

    _, dep = load_np(os.path.abspath(os.path.join(wd, depth_file)), "Non-Color")
    d = dep[::2, ::2, 0].astype(np.float64)   # half res is plenty for a 400x700 grid
    h, w = d.shape
    U, V = np.meshgrid((np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h)
    X, Y = (2 * U - 1) * hx, (2 * V - 1) * hy
    f = fnorm(d)
    vec = np.stack([-X * f, -Y * f, far * f], -1)       # toward origin, on the view ray
    vmax = float(np.abs(vec).max()) + 1e-6
    rgba = np.ones((h, w, 4), np.float32)
    rgba[..., :3] = 0.5 + vec / (2 * vmax)
    vimg = bpy.data.images.new("vec_" + name, w, h, alpha=True, float_buffer=True)
    vimg.colorspace_settings.name = "Non-Color"
    vimg.pixels.foreach_set(rgba.ravel())
    vimg.pack()
    tex = bpy.data.textures.new("vec_" + name, "IMAGE")
    tex.image = vimg
    tex.extension = "EXTEND"
    tex.use_interpolation = True
    tex.use_mipmap = False
    tex.filter_type = "BOX"
    tex.filter_size = 1.0
    mod = ob.modifiers.new("depth", "DISPLACE")
    mod.texture = tex
    mod.texture_coords = "UV"
    mod.uv_layer = me.uv_layers[0].name
    mod.direction = "RGB_TO_XYZ"
    mod.space = "LOCAL"
    mod.mid_level = 0.5
    mod.strength = 2 * vmax * strength

    mat = bpy.data.materials.new("mat_" + name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    ti = nt.nodes.new("ShaderNodeTexImage")
    ti.image = bpy.data.images.load(os.path.abspath(os.path.join(wd, color_file)))
    ti.image.colorspace_settings.name = "sRGB"
    ti.interpolation = "Linear" if alpha else "Cubic"
    ti.extension = "EXTEND"
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0
    outn = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(ti.outputs["Color"], em.inputs["Color"])
    if alpha:
        ti.image.alpha_mode = "STRAIGHT"
        tr = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(ti.outputs["Alpha"], mix.inputs["Fac"])
        nt.links.new(tr.outputs[0], mix.inputs[1])
        nt.links.new(em.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], outn.inputs["Surface"])
        mat.blend_method = "HASHED"
    else:
        nt.links.new(em.outputs["Emission"], outn.inputs["Surface"])
    me.materials.append(mat)
    return ob


def build(o):
    sh = SHOTS[o["shot"]]
    stem = os.path.splitext(IMAGES[sh["img"]])[0]
    wd = os.path.join("work", stem)
    seg = SEGMENTS[o["shot"] - 1]
    handle = WHIPS[o["shot"]] // 2 + 1 if o["shot"] in WHIPS else 0
    nframes = int(round((seg[1] - seg[0]) * FPS)) + handle

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.resolution_x = int(1080 * o["scale"])
    sc.render.resolution_y = int(1920 * o["scale"])
    sc.render.resolution_percentage = 100
    sc.render.fps = FPS
    sc.frame_start, sc.frame_end = 1, nframes
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.image_settings.color_depth = "8"
    world = bpy.data.worlds.new("w")
    world.color = (0, 0, 0)
    sc.world = world

    # ---------- reference frustum ----------
    far = sh["far"]
    lens0 = sh["lens"]
    tan_v = 18.0 / lens0
    tan_h = tan_v * 1080 / 1920
    hx, hy = far * tan_h * (1 + 2 * PAD), far * tan_v * (1 + 2 * PAD)

    # ---------- relief layers ----------
    layered = sh.get("layers", True) and os.path.exists(os.path.join(wd, "fg_pad.png"))
    if layered:
        make_relief("bg", wd, "bg_pad.png", "bgdepth_pad16.png", far, hx, hy, sh["strength"], False)
        make_relief("fg", wd, "fg_pad.png", "fgdepth_pad16.png", far, hx, hy, sh["strength"], True)
    else:
        make_relief("relief", wd, "color_pad.png", "depth_pad16.png", far, hx, hy, sh["strength"], False)
    vmax = 0

    # ---------- points in 3D (depth from the unsmoothed model output) ----------
    _, dep = load_np(os.path.abspath(os.path.join(wd, "depth_raw16.png")), "Non-Color")
    H0, W0 = dep.shape[:2]

    def point3d(x, y):
        ci, cj = int(x * W0), int((1 - y) * H0)
        win = dep[max(cj - 6, 0):cj + 7, max(ci - 6, 0):ci + 7, 0]
        dd = float(np.median(win))
        tt = 1 - sh["strength"] * fnorm(dd)
        return Vector(((2 * x - 1) * tan_h, (1 - 2 * y) * tan_v, -1.0)) * (far * tt), dd

    P, ds = point3d(*sh["subject"])
    dist = P.length
    segf = nframes - handle

    def frame_of(frac):
        return 1 + frac * (segf - 1)

    focus = bpy.data.objects.new("focus", None)
    sc.collection.objects.link(focus)
    fkeys = sh.get("focus") or [(0.0, sh["subject"])]
    for frac, xy in fkeys:
        focus.location = point3d(*xy)[0]
        focus.keyframe_insert("location", frame=frame_of(frac))

    # ---------- camera rig ----------
    rig = bpy.data.objects.new("rig", None)
    sc.collection.objects.link(rig)
    rig.rotation_mode = "ZXY"
    camd = bpy.data.cameras.new("cam")
    camd.sensor_fit = "VERTICAL"
    camd.sensor_height = 36.0
    camd.sensor_width = 36.0
    camd.clip_start = 0.02
    camd.clip_end = far * 3
    camd.dof.use_dof = True
    camd.dof.focus_object = focus
    camd.dof.aperture_fstop = sh["fstop"]
    camd.dof.aperture_blades = 0
    cam = bpy.data.objects.new("cam", camd)
    sc.collection.objects.link(cam)
    cam.parent = rig
    cam.location = -P              # reference camera sits at the world origin
    cam.rotation_mode = "XYZ"
    sc.camera = cam

    zoom = sh.get("zoom", 1.0)
    keys = sh.get("keys") or [(0.0, sh["start"]), (1.0, sh["end"])]
    for frac, k in keys:
        frame = frame_of(frac)
        dx, dy, dz = k.get("rig_loc", (0, 0, 0))
        rig.location = P + Vector((dx, dy, dz)) * dist
        p, y, r = (math.radians(a) for a in k.get("rig_rot", (0, 0, 0)))
        rig.rotation_euler = (p, y, r)
        tl, pn = (math.radians(a) for a in k.get("cam_rot", (0, 0)))
        ax, ay = k.get("aim", (0.5, 0.5))       # aim the frame centre at an image point
        tl += math.atan((1 - 2 * ay) * tan_v)
        pn -= math.atan((2 * ax - 1) * tan_h)
        cam.rotation_euler = (tl, pn, 0)
        camd.lens = k.get("lens", lens0) * zoom
        rig.keyframe_insert("location", frame=frame)
        rig.keyframe_insert("rotation_euler", frame=frame)
        cam.keyframe_insert("rotation_euler", frame=frame)
        camd.keyframe_insert("lens", frame=frame)
    for idb in (rig, cam, camd, focus):
        if idb.animation_data and idb.animation_data.action:
            for fc in idb.animation_data.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "BEZIER"
                    kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
                fc.extrapolation = "CONSTANT"
                fc.update()

    # ---------- border guard: zoom in just enough that no frame leaves the image ----------
    probe = bpy.data.objects["bg" if layered else "relief"]
    lens_fc = [fc for fc in camd.animation_data.action.fcurves if fc.data_path == "lens"][0]
    base = [kp.co[1] / zoom for kp in lens_fc.keyframe_points]

    def set_zoom(z):
        for kp, b in zip(lens_fc.keyframe_points, base):
            kp.co[1] = b * z
        lens_fc.update()

    def overshoot():
        worst = 0.0
        dg = bpy.context.evaluated_depsgraph_get()
        for fr in list(range(1, nframes + 1, 3)) + [nframes]:
            sc.frame_set(fr)
            mw = cam.matrix_world
            hh = 18.0 / camd.lens
            hw = hh * 1080 / 1920
            for u, v in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, -1), (0, 1), (-1, 0), (1, 0)):
                dw = (mw.to_3x3() @ Vector((u * hw, v * hh, -1))).normalized()
                hit, loc, _n, _i = probe.ray_cast(mw.translation, dw, depsgraph=dg)
                if not hit or loc.z > -1e-6:
                    return 9.0
                nx, ny = (loc.x / -loc.z) / tan_h, (loc.y / -loc.z) / tan_v
                worst = max(worst, abs(nx) - 1, abs(ny) - 1)
        return worst

    zdir = os.path.join("work", "zoom")
    os.makedirs(zdir, exist_ok=True)
    zsrc = sh.get("zoom_from")
    zfile = os.path.join(zdir, "%02d.txt" % (zsrc or o["shot"]))
    if zsrc and os.path.exists(zfile):
        zoom = float(open(zfile).read())
        set_zoom(zoom)
    else:
        TOL = 0.02          # at most 1% of the frame may dip into the (mirrored, blurred) overscan
        while overshoot() > TOL and zoom < 1.8:
            zoom *= 1.02
            set_zoom(zoom)
        open(zfile, "w").write("%.5f" % zoom)
    sc.frame_set(1)
    print("ZOOM %.3f overshoot %.3f" % (zoom, overshoot()), flush=True)

    lens_mid = base[0] * zoom
    rad_per_px = 2 * math.atan(18.0 / lens_mid) / 1920
    # handheld: 1-2 px of rotational noise
    hh = sh.get("handheld", 0.0)
    if hh:
        for fc in cam.animation_data.action.fcurves:
            if fc.data_path == "rotation_euler" and fc.array_index in (0, 1):
                m = fc.modifiers.new("NOISE")
                m.scale = 22 + 9 * fc.array_index
                m.strength = 2 * hh * rad_per_px
                m.phase = 13.0 * (fc.array_index + 1)
    for extra in sh.get("shake", []):   # (start frame, end frame, px) burst, e.g. on a flash
        f0, f1, px = extra
        for fc in cam.animation_data.action.fcurves:
            if fc.data_path == "rotation_euler" and fc.array_index in (0, 1):
                m = fc.modifiers.new("NOISE")
                m.scale = 2.2
                m.strength = 2 * px * rad_per_px
                m.phase = 7.0 * (fc.array_index + 3)
                m.use_restricted_range = True
                m.frame_start, m.frame_end = f0, f1
                m.blend_in, m.blend_out = 1, (f1 - f0) * 0.6

    # ---------- engine ----------
    sc.render.use_motion_blur = True
    sc.render.motion_blur_shutter = 0.5
    if o["engine"] == "eevee":
        sc.render.engine = "BLENDER_EEVEE"
        sc.eevee.taa_render_samples = o["samples"]
        sc.eevee.motion_blur_steps = 4
        sc.eevee.bokeh_max_size = 60
    else:
        sc.render.engine = "CYCLES"
        cy = sc.cycles
        cy.device = "CPU"
        cy.samples = o["samples"]
        cy.use_adaptive_sampling = True
        cy.adaptive_threshold = 0.03
        cy.max_bounces = 8
        cy.diffuse_bounces = cy.glossy_bounces = cy.transmission_bounces = 0
        cy.volume_bounces = 0
        cy.transparent_max_bounces = 8
        cy.caustics_reflective = cy.caustics_refractive = False
        cy.filter_width = 1.2
        cy.use_denoising = False   # Ubuntu's Blender build has no OpenImageDenoise
        sc.render.threads_mode = "AUTO"
        sc.render.use_persistent_data = True

    # ---------- compositor: light vignette + subtle animated film grain ----------
    sc.use_nodes = True
    ct = sc.node_tree
    ct.nodes.clear()
    rl = ct.nodes.new("CompositorNodeRLayers")
    ell = ct.nodes.new("CompositorNodeEllipseMask")
    ell.width, ell.height = 0.98, 0.80
    blur = ct.nodes.new("CompositorNodeBlur")
    blur.filter_type = "GAUSS"
    blur.use_relative = True
    blur.factor_x = blur.factor_y = 30
    blur.size_x = blur.size_y = 1
    blur.use_relative = True
    vr = ct.nodes.new("CompositorNodeMapRange")
    vr.inputs["To Min"].default_value = 0.72
    vr.inputs["To Max"].default_value = 1.0
    mul = ct.nodes.new("CompositorNodeMixRGB")
    mul.blend_type = "MULTIPLY"
    gtex = bpy.data.textures.new("grain", "NOISE")
    tn = ct.nodes.new("CompositorNodeTexture")
    tn.texture = gtex
    gm = ct.nodes.new("CompositorNodeMixRGB")
    gm.blend_type = "OVERLAY"
    gm.inputs["Fac"].default_value = 0.07
    comp = ct.nodes.new("CompositorNodeComposite")
    L = ct.links.new
    L(ell.outputs["Mask"], blur.inputs["Image"])
    L(blur.outputs["Image"], vr.inputs["Value"])
    L(rl.outputs["Image"], mul.inputs[1])
    L(vr.outputs["Value"], mul.inputs[2])
    L(mul.outputs["Image"], gm.inputs[1])
    L(tn.outputs["Value"], gm.inputs[2])
    L(gm.outputs["Image"], comp.inputs["Image"])
    if o.get("ref"):   # debug: exact reference pose, no DOF/blur -> must equal the source
        for idb in (rig, cam, camd, focus):
            idb.animation_data_clear()
        rig.location, rig.rotation_euler = P, (0, 0, 0)
        focus.location = P
        cam.rotation_euler = (0, 0, 0)
        camd.lens = lens0
        camd.dof.use_dof = False
        sc.render.use_motion_blur = False
        sc.use_nodes = False
    return sc, nframes, dict(P=tuple(P), dist=dist, disp=ds, vmax=vmax, stem=stem)


def main():
    o = args()
    sc, nframes, info = build(o)
    print("SHOT", o["shot"], info, "frames", nframes, flush=True)
    out = o["out"] or os.path.join("work", "shots", "%02d" % o["shot"])
    os.makedirs(out, exist_ok=True)
    frames = range(1, nframes + 1) if not o["frames"] else [int(x) for x in o["frames"].split(",")]
    if o.get("blend"):
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(o["blend"]))
    for fr in frames:
        if o.get("resume") and os.path.exists(os.path.join(out, "f_%04d.png" % fr)):
            continue
        t0 = time.time()
        sc.frame_set(fr)
        sc.render.filepath = os.path.abspath(os.path.join(out, "f_%04d.png" % fr))
        bpy.ops.render.render(write_still=True)
        print("FRAME %d %.1fs" % (fr, time.time() - t0), flush=True)


main()
