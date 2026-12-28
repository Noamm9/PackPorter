"""Break vanilla 1.8.9 in every way real packs are broken and check that the port is still a valid 26.3 pack.

usage: python -m tests.test_messy OLD.jar TARGET.jar [case ...]
"""
import io
import json
import random
import re
import sys
import tempfile
import time
import traceback
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

from packporter.port import TEX, Porter, decode

CASES = {}
META = json.dumps({"pack": {"pack_format": 1, "description": "test"}}).encode()


def case(function):
    CASES[function.__name__] = function
    return function


def png(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def resized(files, factor):
    def scale(data):
        image = Image.open(io.BytesIO(data)).convert("RGBA")
        return png(image.resize((max(1, int(image.width * factor)), max(1, int(image.height * factor))), Image.NEAREST))

    return {n: scale(d) if n.endswith(".png") else d for n, d in files.items()}


def edit(files, name, function):
    path = f"{TEX}{name}.png"
    files[path] = png(function(Image.open(io.BytesIO(files[path])).convert("RGBA")))
    return files


@case
def vanilla(f): return f
@case
def x32(f): return resized(f, 2)
@case
def x128(f): return resized(f, 8)
@case
def x24_not_a_power_of_two(f): return resized(f, 1.5)
@case
def x8_half_size(f): return resized(f, 0.5)
@case
def x1_tiny(f): return resized(f, 1 / 16)


@case
def mixed_sizes(f):
    rng = random.Random(1)
    parts = {n: resized({n: d}, rng.choice((0.5, 1, 1.5, 2, 3, 4)))[n] for n, d in f.items()}
    return parts


@case
def odd_shapes(f):
    """Sheets cropped or stretched so that width and height no longer have the vanilla ratio."""
    rng = random.Random(2)

    def bend(data):
        image = Image.open(io.BytesIO(data)).convert("RGBA")
        return png(image.resize((max(1, image.width + rng.choice((-7, 0, 5))), max(1, image.height + rng.choice((-3, 0, 9))))))

    return {n: bend(d) if n.endswith(".png") else d for n, d in f.items()}


def subset(seed, share):
    def function(f):
        rng = random.Random(seed)
        return {n: d for n, d in f.items() if n == "pack.mcmeta" or rng.random() < share}
    return function


for seed in range(12): CASES[f"missing_files_{seed}"] = subset(seed, 0.5 if seed % 2 else 0.1)


@case
def corrupt_images(f):
    rng = random.Random(3)

    def damage(data):
        kind = rng.randrange(12)
        if kind == 0: return b""
        if kind == 1: return data[:len(data) // 2]
        if kind == 2: return b"not an image"
        if kind == 3: return data[:40] + bytes(20) + data[60:]
        return data

    return {n: damage(d) if n.endswith(".png") else d for n, d in f.items()}


@case
def no_pack_mcmeta(f): return {n: d for n, d in f.items() if n != "pack.mcmeta"}
@case
def broken_pack_mcmeta(f): return f | {"pack.mcmeta": b'{"pack": {"pack_format": 1, "description": "a'}
@case
def list_pack_mcmeta(f): return f | {"pack.mcmeta": b"[]"}
@case
def bom_pack_mcmeta(f): return f | {"pack.mcmeta": b"\xef\xbb\xbf" + META}
@case
def latin1_pack_mcmeta(f): return f | {"pack.mcmeta": '{"pack":{"pack_format":1,"description":"§cRed"}}'.encode("latin-1")}


@case
def component_description(f):
    description = {"text": "Hi ", "extra": [{"text": "there", "color": "nope", "clickEvent": {"action": "open_url", "value": "x"}}, 5]}
    return f | {"pack.mcmeta": json.dumps({"pack": {"pack_format": "1", "description": description}}).encode()}


@case
def clear_and_black_water(f):
    edit(f, "blocks/water_still", lambda i: Image.new("RGBA", i.size))
    return edit(f, "blocks/water_flow", lambda i: Image.new("RGBA", i.size, (0, 0, 0, 255)))


@case
def static_clock_and_compass(f):
    edit(f, "items/clock", lambda i: i.crop((0, 0, 16, 16)))
    return edit(f, "items/compass", lambda i: i.crop((0, 0, 16, 160)))


@case
def bad_animations(f):
    edit(f, "items/diamond_sword", lambda i: i.resize((16, 40)))
    edit(f, "items/apple", lambda i: i.resize((16, 64)))
    edit(f, "items/bread", lambda i: i.resize((16, 64)))
    edit(f, "blocks/stone", lambda i: i.resize((16, 64)))
    edit(f, "blocks/dirt", lambda i: i.resize((64, 16)))
    metas = {
        "items/diamond_sword": b'{"animation": {"frametime": 2}}', "items/apple": b'{"animation": {"frametime": 0, "frames": [0, 1, 99, {"index": 2, "time": 0}, "x"]}}',
        "items/bread": b'{"animation": []}', "blocks/stone": b'{"animation": {"frametime": "3", "interpolate": "true", "width": 16, "height": 16}}',
        "blocks/dirt": b'{"animation": {}}', "blocks/lava_still": b'{"animation": {"frametime": 2,', "blocks/fire_layer_0": b'{"animation": null}',
    }
    return f | {f"{TEX}{n}.png.mcmeta": d for n, d in metas.items()}


@case
def sixteen_bit_and_palette(f):
    def grey16(n):
        px = np.array(Image.open(io.BytesIO(f[n])).convert("L")).astype(np.uint16) * 257
        return png(Image.fromarray(px))

    for n in ("blocks/stone", "blocks/cobblestone"): f[f"{TEX}{n}.png"] = grey16(f"{TEX}{n}.png")
    for n in ("blocks/dirt", "gui/widgets", "items/apple"):
        path = f"{TEX}{n}.png"
        f[path] = png(Image.open(io.BytesIO(f[path])).convert("RGBA").quantize(32))
    return f


@case
def odd_file_names(f):
    sky = "assets/minecraft/mcpatcher/sky/world0/"
    return f | {
        sky + "Sky (1)é.png": f[f"{TEX}blocks/stone.png"], sky + "sky1.properties": b"source=./Sky (1).png\nblend=add\n",
        TEX + "blocks/Stone Copy.png": f[f"{TEX}blocks/stone.png"], TEX + "blocks/backup/stone.png": b"", "assets/minecraft/mcpatcher/ctm/a b/ctm.properties": b"method=ctm\n",
        "Thumbs.db": b"x", "assets/minecraft/textures/items/apple.png.bak": b"x",
    }


@case
def wrapped_in_a_folder(f): return {f"My Pack/{n}": d for n, d in f.items()}


@case
def black_crosshair_background(f):
    def fill(image):
        sheet = Image.new("RGBA", image.size, (0, 0, 0, 255))
        sheet.alpha_composite(image)
        return sheet

    return edit(f, "gui/icons", fill)


EXPECTED = {
    "black_crosshair_background": lambda get: get("gui/sprites/hud/crosshair")[0, 0, 3] == 0 and (get("gui/sprites/hud/crosshair")[..., 0] == 255).sum() == 17,
    "sixteen_bit_and_palette": lambda get: 100 < get("block/stone")[..., 0].mean() < 150,
    "x24_not_a_power_of_two": lambda get: get("block/stone").shape == (32, 32, 4),
    "static_clock_and_compass": lambda get: (get("item/clock_00") == get("item/clock_63")).all(),
}


def check(porter):
    problems = []
    for name, data in porter.out.items():
        if not re.fullmatch(r"[a-z0-9_./-]+", name): problems.append(f"invalid name {name}")
        if not name.startswith(TEX) or not name.endswith(".png"): continue
        image = Image.open(io.BytesIO(data))
        image.load()
        if name not in porter.jar: problems.append(f"not in the target: {name}")
        if name.startswith(TEX + "block/") and (image.width < 16 or image.width & (image.width - 1)): problems.append(f"lowers the mipmaps: {name} {image.size}")
        if name.startswith((TEX + "colormap/", TEX + "environment/clouds")) and image.size != (256, 256): problems.append(f"read per pixel, wrong size: {name} {image.size}")
        meta = json.loads(porter.out.get(name + ".mcmeta", b"{}"))
        if "animation" not in meta: continue
        animation, side = meta["animation"], min(image.size)
        w, h = animation.get("width", side), animation.get("height", side)
        if image.width % w or image.height % h: problems.append(f"broken animation size: {name} {image.size}")
        count = image.width // w * (image.height // h)
        for frame in animation.get("frames", []):
            index, duration = (frame["index"], frame.get("time", 1)) if isinstance(frame, dict) else (frame, 1)
            if type(index) is not int or not 0 <= index < count or type(duration) is not int or duration < 1: problems.append(f"broken frame: {name} {frame}")
        if type(animation.get("frametime", 1)) is not int or animation.get("frametime", 1) < 1: problems.append(f"broken frametime: {name}")
        if type(animation.get("interpolate", False)) is not bool: problems.append(f"broken interpolate: {name}")
    panorama = [Image.open(io.BytesIO(d)).size for n, d in porter.out.items() if re.search(r"/panorama_[0-5]\.png$", n)]
    if panorama and (len(panorama) != 6 or len(set(panorama)) != 1 or panorama[0][0] != panorama[0][1]): problems.append(f"the game refuses this panorama: {panorama}")
    meta = json.loads(porter.out["pack.mcmeta"])["pack"]
    if not isinstance(meta["description"], str) or meta["min_format"] < 90: problems.append(f"pack.mcmeta {meta}")
    return problems


def run(name, old, target):
    with zipfile.ZipFile(old) as z: base = {n: z.read(n) for n in z.namelist() if n.startswith(TEX) and not n.endswith("/")} | {"pack.mcmeta": META}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "in.zip"
        with zipfile.ZipFile(path, "w") as z:
            for n, d in CASES[name](base).items(): z.writestr(n, d)
        start = time.time()
        try:
            porter = Porter(path, target)
            porter.run()
            porter.save(Path(folder) / "out.zip")
            problems = check(porter)
            if name in EXPECTED and not EXPECTED[name](lambda n: decode(porter.out[f"{TEX}{n}.png"])): problems.append("unexpected pixels")
            count = len(porter.out)
            porter.pack.zip.close()
        except Exception as e:
            last = traceback.extract_tb(e.__traceback__)[-1]
            problems, count = [f"{type(e).__name__}: {str(e)[:90]} ({last.name}:{last.lineno})"], 0
    return problems, f"{name:28} {count:5} files {time.time() - start:5.1f}s"


def main():
    old, target, names = sys.argv[1], sys.argv[2], sys.argv[3:] or list(CASES)
    failed = 0
    with ProcessPoolExecutor(6) as pool:
        for problems, line in pool.map(run, names, [old] * len(names), [target] * len(names)):
            failed += bool(problems)
            print("FAIL" if problems else "ok  ", line, *problems[:4], sep="  ")
    print(f"{failed} failed" if failed else "all ok")
    sys.exit(bool(failed))


if __name__ == "__main__": main()
