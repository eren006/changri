"""官网三个小雪人的三维渲染（作者电脑上重画时用，不随安装包发布）。
用法：python snowmen.py <cai|mai|yue|ground> <输出目录> [宽] [采样] ；要先 pip install bpy numpy，字体用思源黑体粗体（OFL），路径放环境变量 FONT。"""
import bpy, bmesh, sys, os, math, numpy as np
from mathutils import Vector
which, out = sys.argv[1], sys.argv[2]
W = int(sys.argv[3]) if len(sys.argv) > 3 else 720
SPP = int(sys.argv[4]) if len(sys.argv) > 4 else 128
FONT = os.environ.get("FONT", "noto.ttf")
rng = np.random.default_rng(5)
pi = math.pi

def lin(h):
    c = np.array([int(h[i:i+2], 16)/255 for i in (1, 3, 5)])
    return np.where(c <= .04045, c/12.92, ((c+.055)/1.055)**2.4)

# ---------- 材质 ----------
def mat(name, col=None, rough=.6, vcol=False, bump=None, **kw):
    m = bpy.data.materials.new(name); m.use_nodes = True
    n = m.node_tree.nodes; l = m.node_tree.links; b = n["Principled BSDF"]
    if col is not None: b.inputs["Base Color"].default_value = (*lin(col), 1)
    if vcol:
        a = n.new("ShaderNodeAttribute"); a.attribute_name = "Col"; l.new(a.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = rough
    for k, v in kw.items(): b.inputs[k.replace("_", " ")].default_value = v
    if bump:
        t = n.new("ShaderNodeTexNoise"); t.inputs["Scale"].default_value = bump[0]; t.inputs["Detail"].default_value = 6
        c = n.new("ShaderNodeTexCoord"); l.new(c.outputs["Object"], t.inputs["Vector"])
        p = n.new("ShaderNodeBump"); p.inputs["Strength"].default_value = bump[1]; p.inputs["Distance"].default_value = .03
        l.new(t.outputs["Fac"] if "Fac" in t.outputs else t.outputs[0], p.inputs["Height"]); l.new(p.outputs[0], b.inputs["Normal"])
    return m

def glit(name, col=None, rough=.34, k=1.0, scale=210):
    """官网亮片球那种细闪：每个小格子的朝向随机偏一点，少数几片特别亮。"""
    m = mat(name, col, rough, vcol=col is None, Metallic=.35); n = m.node_tree.nodes; l = m.node_tree.links; b = n["Principled BSDF"]
    c = n.new("ShaderNodeTexCoord"); v = n.new("ShaderNodeTexVoronoi"); v.inputs["Scale"].default_value = scale; l.new(c.outputs["Object"], v.inputs["Vector"])
    a = n.new("ShaderNodeVectorMath"); a.operation = "SUBTRACT"; l.new(v.outputs["Color"], a.inputs[0]); a.inputs[1].default_value = (.5, .5, .5)
    q = n.new("ShaderNodeVectorMath"); q.operation = "SCALE"; l.new(a.outputs[0], q.inputs[0]); q.inputs["Scale"].default_value = .95*k
    g = n.new("ShaderNodeNewGeometry"); d = n.new("ShaderNodeVectorMath"); d.operation = "ADD"; l.new(g.outputs["Normal"], d.inputs[0]); l.new(q.outputs[0], d.inputs[1])
    z = n.new("ShaderNodeVectorMath"); z.operation = "NORMALIZE"; l.new(d.outputs[0], z.inputs[0]); l.new(z.outputs[0], b.inputs["Normal"])
    x = n.new("ShaderNodeSeparateColor"); l.new(v.outputs["Color"], x.inputs[0]); t = n.new("ShaderNodeMath"); t.operation = "GREATER_THAN"; t.inputs[1].default_value = .955; l.new(x.outputs[0], t.inputs[0])
    e = n.new("ShaderNodeMath"); e.operation = "MULTIPLY"; e.inputs[1].default_value = .5*k; l.new(t.outputs[0], e.inputs[0]); l.new(e.outputs[0], b.inputs["Emission Strength"]); b.inputs["Emission Color"].default_value = (1, .93, .78, 1)
    return m
RED, GLD, GRN = lin("#a81a28"), lin("#cda043"), lin("#14603c")

def wool_old(name): return mat(name, vcol=True, rough=.92, Sheen_Weight=.5, Sheen_Roughness=.4, bump=(60, .25))
def snow(name): return mat(name, vcol=True, rough=.55, bump=(26, .32), Subsurface_Weight=.35, Subsurface_Scale=.12, Coat_Weight=.15, Coat_Roughness=.25)

# ---------- 网格 ----------
def obj(name, v, f, m, col=None, parent=None, smooth=True):
    me = bpy.data.meshes.new(name); me.from_pydata(np.asarray(v).tolist(), [], f.tolist() if hasattr(f,'tolist') else [tuple(map(int,x)) for x in f]); me.update()
    if col is not None:
        a = me.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
        c = np.ones((len(v), 4), np.float32); c[:, :3] = col; a.data.foreach_set("color", c.ravel())
    if smooth: me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), bool))
    o = bpy.data.objects.new(name, me); bpy.context.collection.objects.link(o); me.materials.append(m)
    if parent: o.parent = parent
    return o

def norms(P):
    du = np.roll(P, -1, 1)-np.roll(P, 1, 1); dv = np.gradient(P, axis=0)
    n = np.cross(du, dv); return n/np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-9)

def surf(name, P, m, H=None, col=None, parent=None):
    """P[行, 圈, 3]，绕圈方向闭合；H 是沿法线鼓起的高度。"""
    if H is not None: P = P+norms(P)*H[..., None]
    r, c = P.shape[:2]; i = np.arange(r-1)[:, None]*c; j = np.arange(c)[None]; k = (j+1) % c
    f = np.stack([i+j, i+k, i+c+k, i+c+j], -1).reshape(-1, 4)
    v = P.reshape(-1, 3); n0 = len(v)
    v = np.vstack([v, P[0].mean(0), P[-1].mean(0)])
    j = j[0]; k = k[0]
    caps = [(int(b), int(a), n0) for a, b in zip(j, k)]+[(int(a)+(r-1)*c, int(b)+(r-1)*c, n0+1) for a, b in zip(j, k)]
    if col is not None:
        col = np.broadcast_to(col, (r, c, 3)).reshape(-1, 3); col = np.vstack([col, col[0], col[-1]])
    return obj(name, v, f.tolist()+caps, m, col, parent)

def ball(name, c, r, m, col=None, parent=None, n=96, fn=None):
    r = np.broadcast_to(r, 3); t = np.linspace(.004, pi-.004, n)[:, None]; a = np.linspace(0, 2*pi, 2*n, endpoint=False)[None]
    d = np.stack([np.sin(t)*np.cos(a), np.sin(t)*np.sin(a), np.repeat(-np.cos(t), 2*n, 1)], -1)
    P = d*r+np.asarray(c)
    return surf(name, P, m, col=fn(d) if fn else col, parent=parent)

def knit(U, V):
    return np.ones(np.broadcast(U, V).shape)   # 亮片布面，不要毛线纹
    best = np.zeros(np.broadcast(U, V).shape); fu = U % 1; fv = V % 1
    for s, cx in ((1, .74), (-1, .26)):
        for k in (-1, 0, 1):
            dv = fv-.5-k; dx = (fu-(cx+s*dv*.2))/.25; dz = dv/.86
            best = np.maximum(best, np.sqrt(np.clip(1-dx*dx-dz*dz, 0, 1)))
    return best

def sweep(name, path, a, b, m, cols, rows, depth, colf, parent=None, up=(0, 0, 1), sm=9):
    """沿一条线织出来的毛线条：path 点列，截面椭圆半径 a（横）b（厚）。"""
    path = np.asarray(path, float); n = rows*sm; s = np.linspace(0, len(path)-1, n)
    k = np.arange(len(path)); C = np.stack([np.interp(s, k, path[:, i]) for i in range(3)], -1)
    T = np.gradient(C, axis=0); T /= np.linalg.norm(T, axis=1, keepdims=True)
    B = np.cross(T, np.broadcast_to(up, T.shape)); B /= np.linalg.norm(B, axis=1, keepdims=True); N = np.cross(B, T)
    nc = cols*sm; th = np.linspace(0, 2*pi, nc, endpoint=False)
    t = np.linspace(0, 1, n); A = np.broadcast_to(a(t) if callable(a) else a, n); D = np.broadcast_to(b(t) if callable(b) else b, n)
    P = C[:, None]+(A[:, None]*np.cos(th))[..., None]*N[:, None]+(D[:, None]*np.sin(th))[..., None]*B[:, None]
    H = knit(np.arange(nc)[None]/sm, np.arange(n)[:, None]/sm)
    c = np.stack([colf(int(i//sm)) for i in range(n)])[:, None]*(.62+.38*H[..., None])
    return surf(name, P, m, H*depth, c, parent)

def strands(name, p, d, L, rad, m, col, parent=None, bend=.25):
    """一撮撮绒毛：每根是三棱细锥。"""
    n = len(p); d = d/np.linalg.norm(d, axis=1, keepdims=True); L = np.broadcast_to(L, n)[:, None]
    q = np.cross(d, rng.normal(size=(n, 3))); q /= np.linalg.norm(q, axis=1, keepdims=True); w = np.cross(d, q)
    mid = p+d*L*.55+q*L*bend*.3; tip = p+d*L+q*L*bend
    v = []; 
    for base, rr in ((p, rad), (mid, rad*.8)):
        for k in range(3): v.append(base+rr*(math.cos(k*2.094)*q+math.sin(k*2.094)*w))
    v.append(tip); v = np.stack(v, 1).reshape(-1, 3); o = np.arange(n)[:, None]*7
    f = [(a, (a+1) % 3, (a+1) % 3+3, a+3) for a in range(3)]; g = [(a+3, (a+1) % 3+3, 6) for a in range(3)]
    F = np.concatenate([o+np.array(x) for x in f]).tolist()+np.concatenate([o+np.array(x) for x in g]).tolist()
    c = np.repeat(np.broadcast_to(col, (n, 3)), 7, 0)
    return obj(name, v, F, m, c, parent)

def sph(n):
    d = rng.normal(size=(n, 3)); return d/np.linalg.norm(d, axis=1, keepdims=True)

def pom(name, c, r, m, cols, parent):
    d = sph(9000); col = np.stack([cols[i] for i in ((np.arctan2(d[:, 2], d[:, 0])/(2*pi)+.5)*len(cols)*2+rng.uniform(-.2, .2, len(d))).astype(int) % len(cols)])*rng.uniform(.75, 1.1, (len(d), 1))
    ball(name+"c", c, r*.7, m, col[0]*.6, parent, 32)
    strands(name, np.asarray(c)+d*r*.55, d+rng.normal(size=d.shape)*.18, r*rng.uniform(.42, .56, len(d)), .0085, m, col, parent, .15)

def furring(name, z, R, r, m, col, parent, zs=1.25, n=26000):
    a = rng.uniform(0, 2*pi, n); b = rng.uniform(0, 2*pi, n)
    e = np.stack([np.cos(a), np.sin(a), 0*a], -1); d = e*np.cos(b)[:, None]+np.array([0, 0, 1])*np.sin(b)[:, None]
    P = e*R+d*np.array([1, 1, zs])*r+np.array([0, 0, z]); c = np.broadcast_to(col, (n, 3))*rng.uniform(.88, 1.0, (n, 1))
    th = np.linspace(0, 2*pi, 40, endpoint=False); t = np.linspace(0, 2*pi, 121)
    E = np.stack([np.cos(t), np.sin(t), 0*t], -1)[:, None]
    surf(name+"c", E*R+(E*np.cos(th)[None, :, None]+np.array([0, 0, zs])*np.sin(th)[None, :, None])*r+np.array([0, 0, z]), m, col=np.asarray(col)*.9, parent=parent)
    strands(name, P, d+rng.normal(size=d.shape)*.55, r*rng.uniform(.35, .75, n), .0075, m, c, parent, .5)

def tube(name, pts, r, m, col=None, parent=None):
    c = bpy.data.curves.new(name, "CURVE"); c.dimensions = "3D"; c.bevel_depth = 1; c.bevel_resolution = 6; c.use_fill_caps = True
    s = c.splines.new("NURBS"); s.points.add(len(pts)-1); s.use_endpoint_u = True; s.order_u = 4; s.resolution_u = 16
    r = np.broadcast_to(r, len(pts))
    for q, p, rr in zip(s.points, pts, r): q.co = (*p, 1); q.radius = rr
    o = bpy.data.objects.new(name, c); bpy.context.collection.objects.link(o); c.materials.append(m)
    if parent: o.parent = parent
    return o

def empty(loc, rot=(0, 0, 0), parent=None):
    o = bpy.data.objects.new("e", None); bpy.context.collection.objects.link(o); o.location = loc; o.rotation_euler = rot
    if parent: o.parent = parent
    return o

def revolve(name, prof, m, parent=None, col=None, n=128, H=None):
    prof = np.asarray(prof, float); a = np.linspace(0, 2*pi, n, endpoint=False)
    P = np.stack([prof[:, :1]*np.cos(a), prof[:, :1]*np.sin(a), np.repeat(prof[:, 1:], n, 1)], -1)
    return surf(name, P, m, H, col, parent)

# ---------- 场景 ----------
bpy.ops.wm.read_factory_settings(use_empty=True)
S = bpy.context.scene; S.render.engine = "CYCLES"; S.cycles.device = "CPU"; S.cycles.samples = SPP
S.cycles.use_denoising = True; S.cycles.denoiser = "OPENIMAGEDENOISE"; S.render.film_transparent = True
S.cycles.max_bounces = 8; S.cycles.use_adaptive_sampling = True; S.cycles.adaptive_threshold = .02
S.view_settings.view_transform = "Khronos PBR Neutral"; S.view_settings.exposure = 0
w = bpy.data.worlds.new("w"); S.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (.95, .91, .84, 1); w.node_tree.nodes["Background"].inputs[1].default_value = .42
def light(loc, tgt, size, e, col):
    L = bpy.data.lights.new("l", "AREA"); L.size = size; L.energy = e; L.color = col
    o = bpy.data.objects.new("l", L); bpy.context.collection.objects.link(o); o.location = loc
    o.rotation_euler = (Vector(tgt)-Vector(loc)).to_track_quat("-Z", "Y").to_euler()
light((-3.6, -5, 6.2), (0, 0, 1.4), 2.2, 430, (1, .93, .82))
light((5, -4, 2.6), (0, 0, 1.4), 3.5, 90, (1, .93, .84))
light((3.2, 4, 5), (0, 0, 1.8), 2.6, 170, (1, .88, .72))
light((0, -5, -1.6), (0, 0, .8), 5, 130, (.93, .95, 1))
light((0, -9, 3.5), (0, 0, 2), 4, 120, (1, .97, .94))
light((-4, 3.5, 3.5), (0, 0, 1.6), 2.6, 130, (1, .92, .80))
cam = bpy.data.cameras.new("c"); co = bpy.data.objects.new("c", cam); bpy.context.collection.objects.link(co); S.camera = co
def shoot(name, loc, tgt, lens, ar):
    co.location = loc; co.rotation_euler = (Vector(tgt)-Vector(loc)).to_track_quat("-Z", "Y").to_euler(); cam.lens = lens
    S.render.resolution_x = W; S.render.resolution_y = int(W*ar); S.render.image_settings.file_format = "PNG"; S.render.image_settings.color_mode = "RGBA"
    S.render.filepath = os.path.join(os.path.abspath(out), name+".png"); bpy.ops.render.render(write_still=True)

WHITE = np.array([.98, .955, .915])*.93
SNOW = snow("snow"); WOOL = glit("wool"); FUR = mat("fur", vcol=True, rough=.9, Sheen_Weight=.4); WF = mat("wf", vcol=True, rough=.9, Sheen_Weight=.6, Emission_Color=(1, .96, .90, 1), Emission_Strength=.16)
BLACK = mat("eye", "#1a1218", .08, Coat_Weight=1.0); SHINE = mat("sh", "#ffffff", .3, Emission_Color=(1, 1, 1, 1), Emission_Strength=1.2)
LINE = mat("line", "#3a2328", .4); TWIG = mat("twig", "#6b4326", .85, bump=(18, .9))
GOLD = mat("gold", "#e2b04a", .25, Metallic=1.0)

def glitter(n, c, r, parent=None):
    """雪上的小亮片"""
    d = sph(n); d = d[d[:, 1] < .2]; P = np.asarray(c)+d*np.asarray(r)*1.004
    M = mat("gl", "#ffffff", .15, Metallic=.6, Emission_Color=(1, .97, .9, 1), Emission_Strength=.8)
    q = np.cross(d, rng.normal(size=d.shape)); q /= np.linalg.norm(q, axis=1, keepdims=True); w2 = np.cross(d, q)
    s = rng.uniform(.005, .011, (len(d), 1)); v = np.stack([P+q*s, P+w2*s, P-q*s, P-w2*s], 1).reshape(-1, 3)
    obj("gl", v, (np.arange(len(d))[:, None]*4+np.arange(4)).tolist(), M, parent=parent, smooth=False)

HR = .84
def onhead(x, z, lift=0):
    z -= .06
    y = -math.sqrt(HR*HR-x*x-(z/.95)**2); d = np.array([x, y, z/.95]); return d*(1+lift/HR)*np.array([1, 1, .95])

def snowman(tilt=(0, 0, 0), eyes="open", mouth="smile"):
    ball("body", (0, 0, .86), (1.08, 1.02, .95), SNOW, WHITE, n=128); glitter(500, (0, 0, .86), (1.08, 1.02, .95))
    H = empty((0, 0, 2.28), tilt)
    ck = [onhead(s*.47, -.17)/HR for s in (-1, 1)]
    def face(d):
        g = sum(np.exp(-(((d*np.array([1, 1, .95])-c)**2).sum(-1))/.022) for c in ck)[..., None]*.38
        return WHITE*(1-g)+lin("#d98a80")*g
    ball("head", (0, 0, 0), (HR, HR, HR*.95), SNOW, parent=H, n=160, fn=face); glitter(380, (0, 0, 0), (HR, HR, HR*.95), H)
    for s in (-1, 1):
        if eyes == "open":
            p = onhead(s*.27, .06, -.02); ball("eye", p, (.050, .032, .060), BLACK, parent=H, n=40)
            ball("hi", onhead(s*.27-.014, .085, .016), (.011, .007, .012), SHINE, parent=H, n=12)
        else:
            tube("lid", [onhead(s*.27+x*.085, .045-.05*(1-x*x), .006) for x in np.linspace(-1, 1, 7)], .014, LINE, parent=H)
            for x in ():
                a = onhead(s*.27+x*.1, .05-.075*(1-x*x), .008); tube("lash", [a, a+np.array([x*.02, -.012, -.022]), a+np.array([x*.045, -.01, -.032])], .010, LINE, parent=H)
    # 胡萝卜鼻子
    t = np.linspace(0, 1, 60); r = .060*(1-t**1.6)**.6*(1+.05*np.sin(t*38))+.002
    E = empty(tuple(onhead(0, -.07, -.05)), (pi/2+.06, 0, .30), H); revolve("nose", np.stack([r, t*.30], -1), mat("carrot", "#d4802c", .5, bump=(14, .3), Subsurface_Weight=.2, Subsurface_Scale=.05), E, n=48)
    if mouth == "open":
        xs = np.linspace(-1, 1, 41); top = [onhead(x*.17, -.235-.02*(1-x*x)+.012, .006) for x in xs]; bot = [onhead(x*.17, -.235-.135*math.sqrt(max(0, 1-x*x))+.012, .006) for x in xs]
        v = np.array(top+bot); obj("mouth", v, [(i, i+1, 42+i, 41+i) for i in range(40)], mat("mo", "#7c1f2c", .5), parent=H)
        ball("tongue", onhead(0, -.315, -.004), (.085, .02, .042), mat("to", "#f0707a", .4), parent=H, n=24)
        tube("lip", top, .014, LINE, parent=H); tube("lip", bot, .014, LINE, parent=H)
    else:
        tube("smile", [onhead(x*.11, -.225-.045*(1-x*x), .004) for x in np.linspace(-1, 1, 9)], .012, LINE, parent=H)
    return H

def scarf(colf, side=1):
    a = np.linspace(0, 2*pi, 61); ring = np.stack([.70*np.cos(a), .66*np.sin(a), 1.60-.05*np.sin(a)*-1+.02*np.cos(a)], -1)
    sweep("scarf", ring, .17, .15, WOOL, 22, 74, .026, colf)
    x = side*.42; T = [(x-.06*side, -.72, 1.62), (x, -.90, 1.52), (x+.07*side, -1.02, 1.30), (x+.12*side, -1.09, 1.05), (x+.15*side, -1.14, .80)]
    T = np.asarray(T); s = np.linspace(0, 4, 40); T = np.stack([np.interp(s, range(5), T[:, i]) for i in range(3)], -1)
    for _ in range(6): T[1:-1] = (T[:-2]+2*T[1:-1]+T[2:])/4
    sweep("tail", T, .055, .19, WOOL, 20, 24, .024, colf, up=(0, -1, .25))
    ball("knot", (x-.06*side, -.80, 1.58), (.17, .12, .17), WOOL, colf(3)*.85, n=48)

TXT = {}
def sign(text, colors, tilt):
    E = empty((0, -1.20, .66), (-.10, tilt, 0)); E.scale = (.86, .92, .90)
    def slab(ww, hh, dd, y, m, bev):
        bpy.ops.mesh.primitive_cube_add(size=2); o = bpy.context.object; o.scale = (ww, dd, hh); bpy.ops.object.transform_apply(scale=True); o.location = (0, y, 0); o.parent = E; o.data.materials.append(m)
        bm = bmesh.new(); bm.from_mesh(o.data); ed = [e for e in bm.edges if abs(e.verts[0].co.y-e.verts[1].co.y) > dd]; bmesh.ops.bevel(bm, geom=ed, offset=bev, segments=12, affect="EDGES", profile=.5); bm.to_mesh(o.data); bm.free()
        q = o.modifiers.new("b", "BEVEL"); q.width = .014; q.segments = 3; q.limit_method = "ANGLE"
    slab(.98, .37, .06, 0, glit("edge", "#cda043"), .13); slab(.945, .335, .03, -.045, mat("card", "#fdf6e4", .5, Subsurface_Weight=.1, Subsurface_Scale=.03), .105)
    f = bpy.data.fonts.load(FONT); step = .55 if len(text) == 3 else .66
    for i, ch in enumerate(text):
        cu = bpy.data.curves.new("t", "FONT"); cu.body = ch; cu.font = f; cu.size = .98 if len(text) == 3 else 1.08; cu.extrude = .012; cu.bevel_depth = .004; cu.bevel_resolution = 2; cu.offset = 0; cu.align_x = "CENTER"; cu.align_y = "CENTER"
        o = bpy.data.objects.new("t", cu); bpy.context.collection.objects.link(o); o.parent = E; o.location = ((i-(len(text)-1)/2)*step, -.088, 0); o.rotation_euler = (pi/2, 0, 0)
        cu.materials.append(mat("ink", colors[i % len(colors)], .65))
    # 牌子顶上的积雪
    x = np.linspace(-.86, .86, 160); th = np.linspace(0, 2*pi, 48, endpoint=False); ph = rng.uniform(0, 6, 4)
    bmp = .5+.22*np.sin(x*5+ph[0])+.16*np.sin(x*9.5+ph[1])+.1*np.sin(x*17+ph[2]); en = np.sqrt(np.clip(1-(np.abs(x)/.865)**5, 0, 1)); hh = (.035+.05*bmp)*en+.002
    dr = np.clip(.5+.5*np.sin(x*7+ph[3])+.3*np.sin(x*15), 0, 1.3)*.075*en
    ct, st = np.cos(th)[None], np.sin(th)[None]; zz = np.where(st > 0, st*hh[:, None], st*(.02+dr[:, None]*(ct < 0)))
    P = np.stack([np.repeat(x[:, None], 48, 1), ct*(.115*en[:, None]+.002), .36+zz], -1); surf("cap", P, SNOW, col=WHITE*1.02, parent=E)
    return E

def mitten(p, col, side, rot=(0, 0, 0), arm=None):
    E = empty(p, rot); cf = lambda i: col
    path = [(0, 0, z) for z in np.linspace(-.17, .19, 30)]
    prof = lambda t: .165*np.sqrt(np.clip(1-((t-.42)/.60)**4, .02, 1))
    sweep("mit", path, prof, lambda t: prof(t)*.72, WOOL, 20, 13, .02, cf, E, up=(1, 0, 0))
    ball("thumb", (-side*.15, -.02, .0), (.075, .07, .11), WOOL, col*.9, E, 32)
    furring("cuff", -.20, .115, .05, WF, WHITE*1.07, E, 1.0, 5000)
    if arm and False: tube("arm", arm, [.055, .05, .045, .04], TWIG)
    return E

def finish(name):
    shoot(name, (0, -11.2, 2.35), (.0, 0, 1.70), 78, 1.22)

if which == "cai":
    R = [RED, GLD, GRN]
    H = snowman((.02, -.07, .10), mouth="smile")
    H = empty((0, .02, .11), (.05, 0, 0), H)
    n = 46*10; rows = 26; t = np.linspace(0, 1, rows*10); a = np.linspace(0, 2*pi, n, endpoint=False); ang = t*pi/2*.985
    prof = np.stack([(HR+.03)*np.cos(ang)**.85, .20+.80*np.sin(ang)], -1)
    P = np.stack([prof[:, :1]*np.cos(a), prof[:, :1]*np.sin(a), np.repeat(prof[:, 1:], n, 1)], -1)
    h = knit(np.arange(n)[None]/10, np.arange(rows*10)[:, None]/10); fade = np.cos(ang)[:, None]**.5
    c = np.stack([R[int(i//10//5.2) % 3] for i in range(rows*10)])[:, None]*(.60+.40*h[..., None])
    surf("hat", P, WOOL, h*.032*fade, c, H)
    furring("brim", .24, HR+.0, .125, WF, WHITE*1.07, H); pom("pom", (0, 0, 1.13), .24, WF, [WHITE*1.05], H)
    scarf(lambda i: R[(i//4) % 3], 1)
    sign("彩色", ["#231c0e"], .05)
    mitten((-.97, -1.16, .74), R[0], -1, (.25, .35, 0), [(-.85, -.2, 1.15), (-1.12, -.55, 1.12), (-1.2, -.9, .95), (-1.0, -1.09, .7)])
    mitten((.97, -1.16, .84), GRN, 1, (.25, -.35, 0), [(.85, -.2, 1.15), (1.12, -.55, 1.15), (1.2, -.9, 1.0), (1.0, -1.09, .8)])
    finish("snowman-cai")

def star(o, d, r, m, parent, rot=0):
    d = np.asarray(d)/np.linalg.norm(d); q = np.cross(d, (0, 0, 1)); q /= np.linalg.norm(q); u = np.cross(q, d); o = np.asarray(o)
    v = [o+d*r*.35]+[o+(r if k % 2 == 0 else r*.45)*(math.sin(k*pi/5+rot)*q+math.cos(k*pi/5+rot)*u)+d*.004 for k in range(10)]
    obj("star", np.array(v), [(0, k+1, (k+1) % 10+1) for k in range(10)], m, parent=parent, smooth=False)

def wheat(base, d, L, parent=None, m=None):
    base = np.asarray(base, float); d = np.asarray(d, float); d /= np.linalg.norm(d); side = np.cross(d, (0, 1, 0)); side /= np.linalg.norm(side); f = np.cross(side, d)
    tube("stalk", [base, base+d*L*.5+side*.02, base+d*L], .014, m[1], parent=parent)
    top = base+d*L*.62
    for i in range(8):
        for k in range(4):
            a = k*pi/2+(i % 2)*pi/4; o = math.cos(a)*side+math.sin(a)*f; p = top+d*(i*.060)+o*.05*(1-i*.06); ax = (d*1.0+o*.42); ax /= np.linalg.norm(ax)
            E = empty(tuple(p), Vector(ax).to_track_quat("Z", "Y").to_euler(), parent); ball("g", (0, 0, 0), (.032, .032, .062), m[0], parent=E, n=16)
            tube("awn", [p+ax*.05, p+ax*.16, p+ax*.27+o*.02], [.006, .004, .002], m[1], parent=parent)

if which == "mai":
    H = snowman((.0, .06, -.06)); G = (glit("grain", "#d9ab4b", k=.6), mat("stalk", "#c49a45", .4, Metallic=.6))
    # 草帽：一圈圈编起来的
    hat = empty((0, .02, .50), (.15, -.07, 0), H); hat.scale = (1.06, 1.06, 1); s = np.linspace(0, 1, 420)
    kx = [0, .22, .30, .36, .43, .62, .80, 1]; pr = [1.50, 1.12, .86, .765, .735, .69, .46, .02]; pz = [-.02, -.045, .0, .05, .16, .50, .70, .735]
    r = np.interp(s, kx, pr); z = np.interp(s, kx, pz)
    for _ in range(300): r[1:-1] = (r[:-2]+2*r[1:-1]+r[2:])/4; z[1:-1] = (z[:-2]+2*z[1:-1]+z[2:])/4
    n = 900; a = np.linspace(0, 2*pi, n, endpoint=False); wob = np.clip((r-.85)/.65, 0, 1)[:, None]*(.05*np.sin(2*a+.6)+.035*np.sin(3*a+1))[None]
    P = np.stack([r[:, None]*np.cos(a), r[:, None]*np.sin(a), z[:, None]+wob], -1)
    L = np.cumsum(np.hypot(np.gradient(r), np.gradient(z))); row = L/L[-1]*30; rf = (row % 1)[:, None]; ri = np.floor(row)[:, None]
    br = np.abs(np.sin(a[None]*75+ri*1.57+rf*3.0)); h = np.sin(rf*pi)**.5*(.55+.45*br)
    tone = .82+.18*np.sin(ri*2.4)+.10*np.sin(a[None]*9+ri*5); col = GLD*1.15*((.45+.55*h)*tone)[..., None]
    o = surf("straw", P, glit("straw", k=.8), h*.020, col, hat); q = o.modifiers.new("s", "SOLIDIFY"); q.thickness = .03
    red = glit("rib", "#a81a28")
    t = np.linspace(0, 1, 24); revolve("band", np.stack([.79-.035*t+.012*np.sin(t*pi), .055+.17*t], -1), red, hat)
    # 蝴蝶结 + 小雏菊 + 帽子上插的麦穗
    B = empty((.42, -.70, .15), (0, .15, .52), hat)
    for sgn in (-1, 1):
        u = np.linspace(0, 2*pi, 60); th = np.linspace(0, 2*pi, 20, endpoint=False)
        ball("loop", (sgn*.15, -.03, .02), (.15, .055, .10), red, parent=B, n=40); E = empty((sgn*.06, -.02, -.10), (0, -sgn*.45, 0), B); ball("tl", (0, 0, -.05), (.05, .02, .15), red, parent=E, n=24)
    ball("kn", (0, -.07, .0), (.055, .05, .065), red, parent=B, n=24)
    wheat((-.38, -.74, .02), (-.42, -.10, 1), .62, hat, G); wheat((-.34, -.77, .02), (-.05, -.16, 1), .56, hat, G)
    pet = mat("petal", "#fffdf6", .6, Subsurface_Weight=.2, Subsurface_Scale=.03); yel = mat("yel", "#f4b52a", .6)
    for (px, py, pz, sc) in ():
        D = empty((px, py, pz), (pi/2-.1, 0, -.35), hat); ball("dc", (0, 0, .02), .042*sc, yel, parent=D, n=20)
        for k in range(10):
            E = empty((0, 0, 0), (0, 0, k*pi/5), D); ball("pt", (.085*sc, 0, 0), (.055*sc, .023*sc, .012), pet, parent=E, n=16)
    scarf(lambda i: RED, -1)
    sign("小麦", ["#231c0e"], -.035)
    gc = RED
    mitten((-.97, -1.16, .82), gc, -1, (.25, .35, 0), [(-.85, -.2, 1.15), (-1.12, -.55, 1.14), (-1.2, -.9, 1.0), (-1.0, -1.09, .8)])
    mitten((.97, -1.16, .76), gc, 1, (.25, -.30, 0), [(.85, -.2, 1.15), (1.12, -.55, 1.13), (1.2, -.9, .97), (1.0, -1.09, .72)])
    for i, (dx, l) in enumerate(((-.02, 1.05), (.16, 1.22), (.34, 1.12), (.50, .98), (.25, .92))):
        wheat((.93+i*.012, -.98+.03*(i % 2), .62), (dx, -.02, 1), l, None, G)
    finish("snowman-mai")

if which == "yue":
    H = snowman((.03, .07, .08), eyes="closed"); NAVY = GRN; NAVY2 = GRN*.8
    vel = glit("velvet")
    H = empty((0, .02, .11), (.05, 0, 0), H)
    K = np.array([(0, 0, .22), (0, 0, .50), (.02, 0, .78), (.12, -.02, 1.02), (.34, -.06, 1.18), (.62, -.12, 1.16), (.86, -.2, .98), (.98, -.28, .70), (1.0, -.33, .44)]); rr = [.88, .84, .70, .52, .38, .28, .20, .13, .07]
    N = 260; s = np.linspace(0, 8, N); C = np.stack([np.interp(s, range(9), K[:, i]) for i in range(3)], -1); R = np.interp(s, range(9), rr)
    for _ in range(260): C[1:-1] = (C[:-2]+2*C[1:-1]+C[2:])/4; R[1:-1] = (R[:-2]+2*R[1:-1]+R[2:])/4
    T = np.gradient(C, axis=0); T /= np.linalg.norm(T, axis=1, keepdims=True); Y = np.array([0, 1., 0]); E1 = np.cross(np.broadcast_to(Y, T.shape), T); E1 /= np.linalg.norm(E1, axis=1, keepdims=True); E2 = np.cross(T, E1)
    a = np.linspace(0, 2*pi, 240, endpoint=False); t = s/8
    fold = (.022*np.sin(5*a[None]+t[:, None]*9)+.03*np.sin(t[:, None]*34+np.cos(a)[None]*1.6)*np.clip((t[:, None]-.2)*3, 0, 1)*np.clip((1-t[:, None])*3, 0, 1)*.8)
    P = C[:, None]+(R[:, None]+fold*R[:, None]*1.2)[..., None]*(np.cos(a)[None, :, None]*E1[:, None]+np.sin(a)[None, :, None]*E2[:, None])
    surf("cap", P, vel, col=NAVY*(1-t[:, None, None])+NAVY2*t[:, None, None], parent=H)
    nn = norms(P)
    def at(ti, ai): i = int(ti*(N-1)); j = int((ai % (2*pi))/(2*pi)*240); return P[i, j]+nn[i, j]*.012, nn[i, j]
    SG = mat("sg", "#e0b55a", .28, Metallic=.9, Emission_Color=(1, .75, .3, 1), Emission_Strength=.12)
    for ti, ai, r0 in ((.12, 4.0, .055), (.20, 5.35, .065), (.30, 4.15, .05), (.36, 5.2, .04), (.47, 4.6, .055), (.58, 5.0, .04), (.68, 4.5, .045), (.13, 5.85, .035), (.22, 3.55, .035)):
        p, d = at(ti, ai); star(p, d, r0*1.25, SG, H, ai)
    def moon(E, R0, m, th=.05):
        k = 60; o = [(R0*math.cos(x), R0*math.sin(x)) for x in np.linspace(.75, 2*pi-.75, k)]; x0, y0 = o[0]; cx = R0*.52; r2 = math.hypot(x0-cx, y0); a0 = math.atan2(y0, x0-cx)
        i = [(cx+r2*math.cos(x), r2*math.sin(x)) for x in np.linspace(a0, 2*pi-a0, k)]
        P = []
        for (ox, oz), (ix, iz) in zip(o, i):
            mx, mz, dx, dz = (ox+ix)/2, (oz+iz)/2, (ox-ix)/2, (oz-iz)/2; w0 = math.hypot(dx, dz)
            P.append([(mx+dx*math.cos(q), th*min(1, w0/(R0*.2))*math.sin(q), mz+dz*math.cos(q)) for q in np.linspace(0, 2*pi, 24, endpoint=False)])
        surf("moon", np.array(P), m, parent=E)
    p, d = at(.215, 4.72); d = np.asarray(d); E = empty(tuple(p+d*.03), (-.25, -.5, 0), H); moon(E, .19, SG, .05)
    furring("brim", .24, HR, .125, WF, WHITE*1.07, H)
    tube("cord", [(1.0, -.33, .46), (1.01, -.34, .38), (1.0, -.35, .30)], .012, GOLD, parent=H); pom("pm", (1.0, -.34, .26), .19, FUR, [WHITE*1.05], H)
    scarf(lambda i: GLD, 1)
    sign("饮月光", ["#231c0e"], .03)
    mc = GRN
    mitten((.97, -1.16, .80), mc, 1, (.25, -.35, 0), [(.85, -.2, 1.15), (1.12, -.55, 1.13), (1.2, -.9, .98), (1.0, -1.09, .78)])
    # 举起来的那只手，端一杯月光
    mitten((-.97, -1.16, .80), mc, -1, (.25, .30, 0), [(-.88, -.2, 1.05), (-1.12, -.45, 1.05), (-1.26, -.7, 1.12), (-1.29, -.84, 1.36)])
    G = empty((-1.12, -1.10, .86), (.05, -.14, 0)); G.scale = (.85, .85, .85); gl = GOLD
    pf = [(.17, 0), (.17, .015), (.05, .035), (.022, .07), (.022, .30), (.05, .335), (.15, .39), (.22, .49), (.245, .62), (.235, .76), (.228, .76), (.236, .62), (.21, .50), (.14, .41), (.02, .37)]
    pf = np.array(pf); sx = np.linspace(0, len(pf)-1, 160); pf = np.stack([np.interp(sx, range(len(pf)), pf[:, i]) for i in (0, 1)], -1)
    for _ in range(14): pf[1:-1] = (pf[:-2]+2*pf[1:-1]+pf[2:])/4
    revolve("goblet", pf, gl, G, n=96)
    revolve("rim", [(.226+.008*math.cos(x), .76+.008*math.sin(x)) for x in np.linspace(0, 2*pi, 13)], GOLD, G)
    lq = mat("liq", "#ffd977", .15, Emission_Color=(1, .72, .28, 1), Emission_Strength=1.1); lp = [(.012, .385), (.13, .418), (.20, .505), (.228, .62), (.228, .635), (.01, .64)]
    lp = np.array(lp); sx = np.linspace(0, 5, 80); revolve("liquid", np.stack([np.interp(sx, range(6), lp[:, i]) for i in (0, 1)], -1), lq, G, n=80)
    M = empty((0, 0, .90), (0, -.45, .2), G); moon(M, .19, SG, .055)
    for x, z, r0 in ((-.25, .98, .035), (.23, 1.10, .045), (-.14, 1.18, .028), (.27, .84, .025)): star((x, -.05, z), (0, -1, 0), r0, SG, G, x)
    finish("snowman-yue")

if which == "pine":
    GR = mat("needle", vcol=True, rough=.75); 
    tube("trunk", [(0, 0, -.1), (0, 0, .3), (0, 0, .6), (0, 0, 1)], .16, TWIG)
    for k in range(7):
        z0 = .55+k*.50; R0 = 1.32*(1-k/7.6); n = 9000 if k < 4 else 6000; u = np.sqrt(rng.uniform(.02, 1, n)); a = rng.uniform(0, 2*pi, n)
        br = 13-k; lobes = .84+.16*np.cos(a*br+k*2); r = u*R0*lobes; z = z0+.55*(1-u)-.10*u*u+rng.uniform(-.05, .05, n)
        p = np.stack([r*np.cos(a), r*np.sin(a), z], -1); d = np.stack([np.cos(a), np.sin(a), -.25+.3*rng.normal(size=n)], -1)+rng.normal(size=(n, 3))*.35
        c = lin("#1f6b46")*rng.uniform(.55, 1.35, (n, 1)); strands("n", p, d, rng.uniform(.12, .22, n), .013, GR, c)
        m = n//2; u = np.sqrt(rng.uniform(.10, 1, m)); a = rng.uniform(0, 2*pi, m); keep = np.sin(a*br+k*2+1.6)+.5*np.sin(a*5+k) > -.25; u, a = u[keep], a[keep]; lobes = .84+.16*np.cos(a*br+k*2); r = u*R0*lobes
        for q in range(0, len(u), 13):
            rr0 = rng.uniform(.04, .13); ball("s", (r[q]*math.cos(a[q]), r[q]*math.sin(a[q]), z0+.55*(1-u[q])-.10*u[q]**2+.075), (rr0*1.5, rr0*1.5, rr0*.7), SNOW, WHITE, n=10)
    for k in range(34):
        t = k/34; a = t*2*pi*4.6; z = .62+t*3.1; R0 = 1.24*(1-t*.93); c = ["#ffd36b", "#e8434c", "#ffd36b", "#5aa8f0"][k % 4]
        ball("L", (R0*math.cos(a), R0*math.sin(a), z), .062, mat("L", c, .2, Emission_Color=(*lin(c), 1), Emission_Strength=1.6), n=16)
    SG = mat("sg", "#ffd873", .25, Metallic=.6, Emission_Color=(1, .75, .3, 1), Emission_Strength=.6); star((0, -.05, 4.30), (0, -1, 0), .27, SG, None); star((0, .05, 4.30), (0, 1, 0), .27, SG, None)
    shoot("snow-pine", (0, -13, 2.7), (0, 0, 2.28), 78, 1.5)

if which == "ground":
    x = np.linspace(-11, 11, 900); y = np.linspace(-4, 7, 260); X, Y = np.meshgrid(x, y)
    Z = .62*np.exp(-(X/6.5)**2)*np.exp(-((Y-1.5)/3.2)**2)+.10*np.sin(X*.9+Y*.5)+.06*np.sin(X*2.1-Y*1.3+1)+.03*np.sin(X*4.7+Y*2.2)
    Z += .55*np.exp(-((X+7)/2.2)**2-((Y-3)/2)**2)+.5*np.exp(-((X-7.2)/2.4)**2-((Y-3)/2)**2)-.02*np.clip(Y-3, 0, 9)**2
    v = np.stack([X, Y, Z], -1).reshape(-1, 3); i = (np.arange(259)[:, None]*900+np.arange(899)[None]).ravel()
    obj("g", v, np.stack([i, i+1, i+901, i+900], -1), SNOW, np.broadcast_to(WHITE, (len(v), 3)))
    M = mat("gl", "#ffffff", .15, Emission_Color=(1, .97, .9, 1), Emission_Strength=1); k = rng.integers(0, len(v), 700); c = v[k]+rng.normal(size=(700, 3))*.01+np.array([0, 0, .015]); q = rng.uniform(.012, .028, (700, 1))
    e1, e2 = np.array([1, 0, 0]), np.array([0, .35, 1]); obj("gl", np.stack([c+e1*q, c+e2*q, c-e1*q, c-e2*q], 1).reshape(-1, 3), np.arange(700)[:, None]*4+np.arange(4), M, smooth=False)
    light((0, -6, 9), (0, 1, 0), 9, 900, (1, .96, .90)); shoot("snow-ground", (0, -22, 5.2), (0, 0, .28), 50, .20)
