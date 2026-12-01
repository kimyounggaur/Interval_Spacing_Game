#!/usr/bin/env python3
"""Prepare the shipped 3D-derived WebP scenes and sprites from the approved pack.

Run from the repository root with
python scripts/prepare-remaster-media.py --source-root /path/to/Interval_Railway_3D_Assets

The source GLBs and 1024px PNGs stay in the original downloadable asset pack.
Only compressed game media is emitted into public/art.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

PARSER = argparse.ArgumentParser(description=__doc__)
PARSER.add_argument("--source-root", type=Path, required=True)
PARSER.add_argument("--scenes-only", action="store_true", help="Reuse existing optimized sprites and regenerate scene compositions only.")
ARGS = PARSER.parse_args()
SOURCE = ARGS.source_root.resolve()
REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "public/art"
OUT.mkdir(exist_ok=True)
(OUT / "3d").mkdir(exist_ok=True)
W, H = 1280, 549
LANCZOS = Image.Resampling.LANCZOS
images: dict[str, Image.Image] = {}
source_paths = {p.stem: p for p in SOURCE.glob("*/*.png")}
used_sources: set[str] = set()


def source(name: str) -> Image.Image:
    used_sources.add(name)
    if name not in images:
        img = Image.open(source_paths[name]).convert("RGBA")
        images[name] = img.crop(img.getchannel("A").getbbox())
    return images[name].copy()


def provenance(name: str) -> dict:
    path = source_paths[name]
    return {
        "source": "Interval_Railway_3D_Assets/" + str(path.relative_to(SOURCE)),
        "source_dimensions": list(Image.open(path).size),
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def encode(img: Image.Image, path: Path, quality: int = 81) -> dict:
    img.save(path, "WEBP", quality=quality, method=3, exact=True)
    raw = path.read_bytes()
    return {
        "url": "/art/" + str(path.relative_to(OUT)),
        "width": img.width, "height": img.height,
        "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
        "encoding": {"format": "webp", "quality": quality, "crop": True},
    }


def blank_station_render(name: str, tmp: Path) -> Image.Image:
    """Remove fixed text geometry from a derived render, keeping the source intact."""
    path = source_paths[name].with_suffix(".glb")
    raw = path.read_bytes()
    length = struct.unpack_from("<I", raw, 12)[0]
    scene = json.loads(raw[20:20 + length])
    if name == "natural_note_marker":
        for node in scene["nodes"]:
            if node.get("name") in {"Korean note name", "Letter name", "Label filigree"}:
                node.pop("mesh", None)
    else:
        for mesh in scene["meshes"]:
            if mesh["name"] == "04 • Central C nameplate":
                # The letters share their own timber/ink material primitives.
                mesh["primitives"] = [p for p in mesh["primitives"] if p["material"] not in {4, 11}]
    chunk = json.dumps(scene, separators=(",", ":"), ensure_ascii=False).encode()
    chunk += b" " * (-len(chunk) % 4)
    binary = raw[28 + length:]
    model = tmp / (name + ".glb")
    model.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(chunk) + len(binary))
                     + struct.pack("<I4s", len(chunk), b"JSON") + chunk
                     + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
    image = render_neutral_scene(scene, binary, tmp)
    return image.crop(image.getchannel("A").getbbox())


def render_neutral_scene(scene: dict, binary: bytes, temp: Path) -> Image.Image:
    """Render the blanked GLB with smooth normals and a small CPU z-buffer."""
    import ctypes

    csource = temp / "raster.c"
    library = temp / "raster.so"
    csource.write_text(CPU_RASTER)
    if not library.exists():
        subprocess.run(["cc", "-O3", "-fPIC", "-shared", str(csource), "-o", str(library), "-lm"], check=True)
    draw = ctypes.CDLL(str(library)).draw
    draw.argtypes = [ctypes.c_int] * 3 + [ctypes.c_void_p] * 7
    kinds = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    components = {"VEC3": 3, "SCALAR": 1}
    def array(index):
        access = scene["accessors"][index]
        buf = scene["bufferViews"][access["bufferView"]]
        count = components[access["type"]]
        dtype = np.dtype(kinds[access["componentType"]])
        return np.ndarray((access["count"], count), dtype, buffer=binary,
                          offset=buf.get("byteOffset", 0) + access.get("byteOffset", 0),
                          strides=(buf.get("byteStride", count * dtype.itemsize), dtype.itemsize))
    positions=[]; normals=[]; faces=[]; material_ids=[]; offset=0
    def visit(index, parent):
        nonlocal offset
        node = scene["nodes"][index]
        if "matrix" in node:
            transform = np.asarray(node["matrix"]).reshape(4, 4).T
        else:
            x,y,z,w=node.get("rotation",[0,0,0,1])
            transform=np.eye(4)
            transform[:3,:3] = np.array([
                [1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]]) @ np.diag(node.get("scale",[1,1,1]))
            transform[:3,3]=node.get("translation",[0,0,0])
        transform=parent@transform
        if "mesh" in node:
            for prim in scene["meshes"][node["mesh"]]["primitives"]:
                p=array(prim["attributes"]["POSITION"])
                n=array(prim["attributes"]["NORMAL"])
                positions.append(p@transform[:3,:3].T+transform[:3,3])
                normals.append(n@np.linalg.inv(transform[:3,:3]))
                f=array(prim["indices"]).reshape(-1,3)
                faces.append(f+offset)
                material_ids.append(np.full(len(f),prim["material"]))
                offset+=len(p)
        for child in node.get("children",[]):visit(child,transform)
    for node in scene["scenes"][scene.get("scene",0)]["nodes"]:visit(node,np.eye(4))
    def normalize(v): return v/np.maximum(np.linalg.norm(v,axis=-1,keepdims=True),1e-10)
    def f32(v):return np.ascontiguousarray(v,dtype=np.float32)
    def axis(v):
        v=np.concatenate(v)
        return np.stack((v[:,0],-v[:,2],v[:,1]),axis=1)
    p=f32(axis(positions));n=f32(normalize(axis(normals)))
    f=np.ascontiguousarray(np.concatenate(faces),np.int32)
    ids=np.ascontiguousarray(np.concatenate(material_ids),np.int32)
    width=768
    view=normalize(np.array([-.53,-1,.42]))
    right=normalize(np.cross([0,0,1],view));up=normalize(np.cross(view,right))
    projected=p@np.stack((right,-up,view)).T
    low,high=projected.min(0),projected.max(0)
    scale=width/max((high-low)[:2])/1.05
    projected=f32(projected*[scale,scale,1]+np.array([width/2,width/2,0])-(low+high)/2*[scale,scale,0])
    depth=np.full((width,width),-1e10,np.float32)
    normal_map=np.zeros((width,width,3),np.float32)
    mat_map=np.zeros((width,width),np.int32)
    draw(width,width,len(f),*[a.ctypes.data for a in [projected,n,f,ids,depth,normal_map,mat_map]])
    ys,xs=np.where(depth>-1e9);normal=normalize(normal_map[ys,xs])
    normal=np.where((normal@view<0)[:,None],-normal,normal)
    materials=scene["materials"]
    cols=np.array([m.get("pbrMetallicRoughness",{}).get("baseColorFactor",[1,1,1,1])[:3] for m in materials])
    rough=np.array([m.get("pbrMetallicRoughness",{}).get("roughnessFactor",1) for m in materials])
    metal=np.array([m.get("pbrMetallicRoughness",{}).get("metallicFactor",1) for m in materials])
    mi=mat_map[ys,xs];col=cols[mi];rough=rough[mi];metal=metal[mi]
    lit=col*(.36+.07*normal[:,2,None]);spec=np.zeros_like(lit)
    for vector,energy,tint in [((-1.2,-1.6,2.1),.89,[1,.92,.81]),((1.6,-1.1,1.1),.45,[.82,.91,1]),((.6,1.5,1.9),.77,[1,.95,.82])]:
        direction=normalize(np.array(vector))
        diffuse=np.maximum(normal@direction,0)
        lit+=col*((1-.5*metal)*diffuse*energy)[:,None]*tint
        half=normalize(direction+view)
        shine=np.maximum(normal@half,0)**(5+68*(1-rough)**2)
        f0=.035*(1-metal[:,None])+col*metal[:,None]
        spec+=f0*(shine*energy*.68)[:,None]*tint
    rgb=np.clip(lit*.77+spec,0,1)
    rgb=np.where(rgb<=.0031308,rgb*12.92,1.055*rgb**(1/2.4)-.055)
    output=np.zeros((width,width,4),np.uint8)
    output[ys,xs,:3]=(rgb*255+.5).astype("uint8");output[ys,xs,3]=255
    return Image.fromarray(output).resize((384,384),LANCZOS)


CPU_RASTER = r"""
#include <math.h>
static inline int clip(int v,int l,int h){return v<l?l:(v>h?h:v);}
void draw(int w,int h,int count,float* pts,float* normals,int* face,int* materials,float* depth,float* nmap,int* mmap){
 for(int f=0;f<count;f++){
  int i0=face[3*f],i1=face[3*f+1],i2=face[3*f+2];
  float *q=pts+3*i0,*r=pts+3*i1,*s=pts+3*i2;
  float a=r[0]-q[0],b=r[1]-q[1],c=s[0]-q[0],d=s[1]-q[1],det=a*d-b*c;
  if(fabsf(det)<1e-8)continue;
  float id=1.f/det;
  int lx=clip((int)floorf(fminf(q[0],fminf(r[0],s[0]))),0,w-1),hx=clip((int)ceilf(fmaxf(q[0],fmaxf(r[0],s[0]))),0,w-1);
  int ly=clip((int)floorf(fminf(q[1],fminf(r[1],s[1]))),0,h-1),hy=clip((int)ceilf(fmaxf(q[1],fmaxf(r[1],s[1]))),0,h-1);
  for(int y=ly;y<=hy;y++)for(int x=lx;x<=hx;x++){
   float e=x+.5f-q[0],g=y+.5f-q[1],u=(e*d-g*c)*id,v=(a*g-b*e)*id,t=1-u-v;
   if(u<-.000001f||v<-.000001f||t<-.000001f)continue;
   int j=y*w+x;float z=t*q[2]+u*r[2]+v*s[2];
   if(z<=depth[j])continue;
   depth[j]=z;mmap[j]=materials[f];
   for(int k=0;k<3;k++)nmap[3*j+k]=t*normals[3*i0+k]+u*normals[3*i1+k]+v*normals[3*i2+k];
  }
 }
}
"""



def fitted(image: Image.Image, width: int | None = None, height: int | None = None) -> Image.Image:
    ratio = min(width / image.width if width else 1e6, height / image.height if height else 1e6)
    return image.resize((round(image.width * ratio), round(image.height * ratio)), LANCZOS)


def gradient(top: tuple, bottom: tuple, height: int = H) -> Image.Image:
    y = np.linspace(0, 1, height)[:, None, None]
    arr = np.broadcast_to(np.asarray(top)[None, None, :] * (1 - y)
                          + np.asarray(bottom)[None, None, :] * y, (height, W, 3)).astype("uint8")
    return Image.fromarray(arr).convert("RGBA")


def ellipse_shadow(canvas: Image.Image, box: tuple, opacity: int = 44, blur: int = 14):
    layer = Image.new("RGBA", canvas.size)
    ImageDraw.Draw(layer).ellipse(box, fill=(48, 57, 39, opacity))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)))


def asset(canvas: Image.Image, name: str, cx: float, bottom: float, width: float,
          flip: bool = False, opacity: float = 1, shadow: bool = True) -> None:
    img = fitted(source(name), width=round(width), height=max(1, round(bottom - 28)))
    if flip:
        img = ImageOps.mirror(img)
    if opacity != 1:
        img.putalpha(img.getchannel("A").point(lambda a: round(a * opacity)))
    left = round(cx - img.width / 2)
    y = round(bottom - img.height)
    if shadow:
        ellipse_shadow(canvas, (left + img.width * .13, bottom - 6,
                               left + img.width * .91, bottom + img.height * .045), 42, max(3, int(width / 24)))
    canvas.alpha_composite(img, (left, y))


def landscape(mood: str, seed: int = 19) -> Image.Image:
    colors = {
        "meadow": ((226, 236, 216), (250, 239, 208), (169, 190, 137), (122, 157, 112)),
        "village": ((224, 235, 224), (250, 238, 209), (177, 189, 156), (128, 157, 131)),
        "mountains": ((212, 228, 232), (248, 234, 206), (167, 178, 159), (126, 149, 135)),
        "coast": ((203, 227, 230), (245, 236, 206), (141, 182, 180), (100, 157, 160)),
        "night": ((24, 48, 62), (95, 116, 116), (54, 83, 88), (39, 68, 75)),
    }
    top, bottom, far, near = colors[mood]
    canvas = gradient(top, bottom)
    draw = ImageDraw.Draw(canvas)
    sun = Image.new("RGBA", canvas.size)
    sd = ImageDraw.Draw(sun)
    if mood == "night":
        sd.ellipse((960, 35, 1016, 91), fill=(250, 228, 173, 230))
        sd.ellipse((974, 23, 1030, 79), fill=(*top, 255))
        rng = random.Random(197)
        for _ in range(50):
            x, y = rng.randint(15, 1265), rng.randint(13, 190)
            r = rng.choice([1, 1, 1, 2])
            sd.ellipse((x-r,y-r,x+r,y+r),fill=(237,228,192,rng.randint(85,185)))
    else:
        sd.ellipse((964, 38, 1040, 114), fill=(255, 245, 213, 184))
        sd.ellipse((905, -21, 1099, 173), fill=(255, 243, 213, 40))
    canvas.alpha_composite(sun.filter(ImageFilter.GaussianBlur(.25)))
    draw = ImageDraw.Draw(canvas)
    rng = random.Random(seed)
    for level, color, base, amp in [(0, far, 215, 44), (1, near, 262, 34)]:
        points = [(x, base + amp * math.sin(x / 240 + seed + level) +
                   amp * .33 * math.cos(x / 110 + seed)) for x in range(-10, W + 11, 8)]
        draw.polygon(points + [(W,H),(0,H)], fill=color)
    # A broad, empty station apron keeps the game's dynamic notes easy to read.
    if mood == "night":
        floor = gradient((81,106,102),(229,220,191))
    else:
        floor = gradient((209,213,173),(245,231,199))
    mask = Image.new("L",(W,H))
    md = ImageDraw.Draw(mask)
    md.polygon([(0,325),(W,278),(W,H),(0,H)],fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(18))
    canvas.paste(floor,(0,0),mask)
    # Subtle board-game contour lines and a distant rail bed add depth.
    draw=ImageDraw.Draw(canvas)
    for y in [382,425,477,537]:
        draw.line([(0,y),(W,y-34)],fill=(216,204,174,255),width=1)
    return canvas


def pine(canvas: Image.Image, x: float, y: float, height: float, night: bool = False):
    draw = ImageDraw.Draw(canvas)
    trunk=(91,87,61,255) if not night else (44,66,66,255)
    sides=[(67,105,77,255),(89,128,89,255),(117,145,100,255)] if not night else [(37,70,74,255),(45,81,83,255),(63,97,93,255)]
    h=height
    draw.line((x,y,x,y-h*.85),fill=trunk,width=max(1,int(h*.055)))
    for k,(start,end,w) in enumerate([(.12,.66,.25),(.33,.82,.20),(.56,1,.145)]):
        bx,by=x,y-h*start
        top=(x-2,y-h*end)
        draw.polygon([(x-w*h,by),top,(x+w*h,by)],fill=sides[1])
        draw.polygon([(x-w*h,by),top,(x,by-h*.05)],fill=sides[0])
        draw.polygon([top,(x+w*h,by),(x,by-h*.05)],fill=sides[2])


def row_trees(canvas: Image.Image, night=False, seed=41):
    rng=random.Random(seed)
    items=[(rng.randint(8,1272),rng.randint(227,309),rng.randint(36,83)) for _ in range(30)]
    for x,y,h in sorted(items,key=lambda p:p[1]):
        pine(canvas,x,y,h,night)


def prepare_sprites(tmp: Path) -> list[dict]:
    specs = [
        ("popo-default","popo_default",None,400),
        ("popo-happy","popo_happy",None,400),
        ("popo-curious","popo_curious",None,400),
        ("popo-counting","popo_counting",None,400),
        ("steam-locomotive","steam-locomotive",420,None),
        ("station-central","central-c-clock-marker",None,240),
        ("station-natural","natural_note_marker",None,160),
        ("tunnel","04_Night_Tunnel_Portal",180,None),
        ("destination-pennant","destination_pennant",None,150),
        ("rail-buffer-stop","rail_buffer_stop",170,None),
        ("route-intro","route_meadow",None,150),
        ("route-basic","route_village",None,150),
        ("route-full","route_summit",None,150),
        ("route-ear","route_midnight",None,150),
        ("route-mixed","route_coast",None,150),
        ("ticket-degree","ticket_degree",360,None),
        ("ticket-read","ticket_read",360,None),
        ("ticket-make","ticket_make",360,None),
        ("ticket-ear","ticket_ear",360,None),
        ("ticket-semitone","ticket_semitone",360,None),
        ("notebook","interval_notebook",None,240),
        ("ruler","interval_ruler",400,None),
        ("stamp-full","mastery_stamp_full",None,180),
        ("stamp-half","mastery_stamp_half",None,180),
    ]
    result=[]
    for name,original,width,height in specs:
        img=source(original)
        adaptation=None
        if name in {"station-central","station-natural"}:
            img=blank_station_render(original,tmp)
            adaptation="Fixed note lettering removed from derived GLB geometry before rendering, for live theory labels."
        img=fitted(img,width,height)
        entry=encode(img,OUT/"3d"/(name+".webp"),82)
        print("sprite",name,entry["bytes"],flush=True)
        entry.update({"role":name,**provenance(original)})
        if adaptation:
            entry["adaptation"]=adaptation
            entry["encoding"]["neutralized_labels"]=True
            glb=source_paths[original].with_suffix(".glb")
            entry["source_glb"]="Interval_Railway_3D_Assets/"+str(glb.relative_to(SOURCE))
            entry["source_glb_sha256"]=hashlib.sha256(glb.read_bytes()).hexdigest()
        result.append(entry)
    return result


def prepare_scenes() -> list[dict]:
    scenes=[]
    def save(name,role,canvas,start):
        entry=encode(canvas.convert("RGB"),OUT/(name+".webp"),82)
        entry["role"]=role
        entry["composition"]={
            "sources":[provenance(n) for n in sorted(used_sources-start)],
            "method":"GLB-derived PNG composition on a custom miniature landscape, authored in prepare-remaster-media.py.",
        }
        entry["encoding"]["crop"]=False
        scenes.append(entry)
        print("scene",name,entry["bytes"],flush=True)
    # A station forecourt, all designed around the center third for phone crops.
    used_sources.clear();start=set();c=landscape("meadow",6);row_trees(c,seed=23)
    asset(c,"02_Meadow_Windmill",168,325,112,opacity=.85)
    asset(c,"03_Village_Clock_Tower",1110,316,76,opacity=.83)
    asset(c,"01_Station_Hall",675,334,405)
    asset(c,"passenger-forest",818,433,270)
    asset(c,"steam-locomotive",553,431,285)
    asset(c,"station_clock",341,379,43)
    asset(c,"destination_pennant",924,401,65)
    asset(c,"popo_default",988,468,116)
    save("title-hero","hero",c,start)

    used_sources.clear();start=set();c=landscape("meadow",3);row_trees(c,seed=52)
    asset(c,"curved_track",866,355,240,shadow=False)
    asset(c,"02_Meadow_Windmill",644,315,165)
    asset(c,"01_Station_Hall",1041,321,267,opacity=.86)
    asset(c,"03_Village_Clock_Tower",130,300,76,opacity=.8)
    asset(c,"passenger-forest",350,352,248)
    save("meadow","intro",c,start)

    used_sources.clear();start=set();c=landscape("village",5);row_trees(c,seed=6)
    asset(c,"01_Station_Hall",792,335,340)
    asset(c,"03_Village_Clock_Tower",459,312,120)
    asset(c,"02_Meadow_Windmill",119,308,129,opacity=.8)
    asset(c,"passenger-blue",367,351,256)
    asset(c,"station_clock",1019,346,42)
    save("village","basic",c,start)

    used_sources.clear();start=set();c=landscape("mountains",2)
    asset(c,"alpine-pass-diorama",707,352,520)
    asset(c,"passenger-ochre",262,350,263)
    asset(c,"03_Village_Clock_Tower",1148,329,72,opacity=.84)
    save("mountains","full",c,start)

    used_sources.clear();start=set();c=landscape("night",19);row_trees(c,True,16)
    # Dim the warm model lighting so that the signal and lanterns stay prominent.
    asset(c,"04_Night_Tunnel_Portal",686,340,300)
    asset(c,"passenger-burgundy",327,349,260)
    asset(c,"tunnel_wall_lantern",974,307,38)
    glow=Image.new("RGBA",c.size);gd=ImageDraw.Draw(glow)
    gd.ellipse((919,198,1019,307),fill=(255,192,90,47))
    c.alpha_composite(glow.filter(ImageFilter.GaussianBlur(26)))
    save("night-tunnel","ear",c,start)

    used_sources.clear();start=set();c=landscape("coast",8)
    d=ImageDraw.Draw(c)
    for y in range(232,335,13):
        for x in range(0,W,95):
            shift=(y//13%3)*24
            d.arc((x+shift,y,x+50+shift,y+11),0,180,fill=(203,224,211,140),width=2)
    asset(c,"05_Sea_Railway_Viaduct",700,315,470)
    asset(c,"06_Coastal_Lighthouse",1075,320,148)
    asset(c,"passenger-charcoal",260,355,245)
    save("sea-bridge","mixed",c,start)

    # The route picker uses a paper relief map with the same five landmarks.
    used_sources.clear();start=set()
    c=gradient((237,232,205),(221,218,181),853)
    d=ImageDraw.Draw(c)
    rng=random.Random(42)
    for k in range(5):
        for i in range(5):
            cx,cy=200+i*260+rng.randint(-50,50),130+k*190
            d.arc((cx-240,cy-150,cx+200,cy+145),172,350,fill=(211,214,183,255),width=2)
    route=[(225,212),(519,168),(923,207),(1017,537),(597,657),(249,537)]
    d.line(route+[route[0]],fill=(132,112,69,89),width=16,joint="curve")
    d.line(route+[route[0]],fill=(241,231,192,245),width=9,joint="curve")
    for px,py in route:
        d.ellipse((px-17,py-6,px+17,py+6),fill=(60,70,45,35))
    asset(c,"02_Meadow_Windmill",231,225,142)
    asset(c,"03_Village_Clock_Tower",531,240,114)
    asset(c,"alpine-pass-diorama",916,282,375)
    asset(c,"04_Night_Tunnel_Portal",1030,561,231)
    asset(c,"05_Sea_Railway_Viaduct",613,680,410)
    asset(c,"06_Coastal_Lighthouse",258,578,141)
    asset(c,"straight_track",239,415,196,shadow=False)
    asset(c,"01_Station_Hall",632,484,419)
    save("route-map","map",c,start)
    return scenes


def main():
    if ARGS.scenes_only:
        sprites = json.loads((OUT/"media-manifest.json").read_text())["sprites"]
    else:
        with tempfile.TemporaryDirectory(prefix="railway-media-") as directory:
            sprites=prepare_sprites(Path(directory))
    # Clear previous sprite references so scene provenance lists its own assets.
    used_sources.clear()
    scenes=prepare_scenes()
    total=sum(a["bytes"] for a in scenes+sprites)
    manifest={
        "pack":"Interval Railway 3D Remaster",
        "prepared":"2026-12-01",
        "source_library_file_id":"libfile_fde3_f-72d4ed0e55e4819189fa6d041b3d8603_92460b995f488191a76771d45bb40546",
        "purpose":"Direct GLB-derived rendered assets, optimized for the same offline game and live theory labels.",
        "raster_count":len(scenes),"sprite_count":len(sprites),"svg_count":64,
        "total_raster_bytes":sum(a["bytes"] for a in scenes),
        "total_sprite_bytes":sum(a["bytes"] for a in sprites),
        "total_media_bytes":total,"assets":scenes,"sprites":sprites,
    }
    (OUT/"media-manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({"scenes":len(scenes),"sprites":len(sprites),"media_bytes":total}))


if __name__=="__main__":
    main()
