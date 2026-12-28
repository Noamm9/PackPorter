"""Port an old Minecraft resource pack to a modern version.

usage: port.py PACK.zip --jar CLIENT.jar --out PORTED.zip [--report REPORT.md]

The target client jar is the source of truth: a texture is only written to a path that exists in it.
"""
import argparse
import io
import json
import re
import zipfile
import zlib
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

DATA = Path(__file__).resolve().parent.parent / "data"
TEX = "assets/minecraft/textures/"
WATER_TINT_LUMINANCE = 0.299 * 0x3F + 0.587 * 0x76 + 0.114 * 0xE4
MOONS = "full_moon waning_gibbous third_quarter waning_crescent new_moon waxing_crescent first_quarter waxing_gibbous".split()
CTM_FACES_TILES = "0-46"
READ_PER_PIXEL = ("colormap/", "environment/clouds")
INVERTED_SPRITES = "gui/sprites/hud/crosshair"
UNREADABLE = (OSError, ValueError, SyntaxError, EOFError, RuntimeError, NotImplementedError, zlib.error, zipfile.BadZipFile, Image.DecompressionBombError)


class PackError(Exception):
    """The input cannot be ported at all; the message is meant for the user."""


def decode(data):
    image = Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "GIF", "BMP"))
    if image.mode.startswith("I"): image = Image.fromarray((np.array(image) // 257).astype(np.uint8))  # 16-bit greyscale
    return np.array(image.convert("RGBA"))


def encode(px):
    buffer = io.BytesIO()
    Image.fromarray(px.astype(np.uint8)).save(buffer, "PNG")
    return buffer.getvalue()


def luminance(px):
    return px[..., 0] * 0.299 + px[..., 1] * 0.587 + px[..., 2] * 0.114


def scale(px, width, height):
    """Nearest neighbour, to keep pixel art sharp."""
    h, w = px.shape[:2]
    if (w, h) == (width, height): return px
    return px[np.arange(height) * h // height][:, np.arange(width) * w // width]


def clean_name(name):
    return re.sub(r"[^a-z0-9_./-]", "_", name.lower())


def plain_text(component):
    """Old text components can hold events and colours that the current format rejects."""
    if isinstance(component, dict): return plain_text(component.get("text", "")) + plain_text(component.get("extra", []))
    if isinstance(component, list): return "".join(plain_text(c) for c in component)
    return str(component)


class Folder:
    """An unzipped pack, readable like a ZipFile."""

    def __init__(self, path):
        self.path = Path(path)

    def namelist(self):
        return [p.relative_to(self.path).as_posix() for p in self.path.rglob("*") if p.is_file()]

    def read(self, name):
        return (self.path / name).read_bytes()

    def close(self):
        pass


class Zip:
    def __init__(self, path):
        try: self.zip = Folder(path) if Path(path).is_dir() else zipfile.ZipFile(path)
        except zipfile.BadZipFile: raise PackError("This is not a .zip file, or it is damaged.") from None
        names = [n for n in self.zip.namelist() if not n.endswith("/")]
        # Some packs are zipped with a wrapping folder.
        self.root = min((n.split("assets/minecraft/")[0] for n in names if "assets/minecraft/" in n), key=len, default="")
        self.names = {n[len(self.root):] for n in names if n.startswith(self.root)}

    def __contains__(self, name):
        return name in self.names

    def read(self, name):
        return self.zip.read(self.root + name)

    def json(self, name):
        data = self.read(name)
        try: text = data.decode("utf-8-sig")
        except UnicodeDecodeError: text = data.decode("latin-1")
        return json.loads(text, strict=False)

    def image(self, name):
        return decode(self.read(name))


class Porter:
    def __init__(self, pack, jar):
        self.pack, self.jar = Zip(pack), Zip(jar)
        self.renames = json.loads((DATA / "renames.json").read_text())
        self.sprites = json.loads((DATA / "sprites.json").read_text())
        self.entities = json.loads((DATA / "entities.json").read_text())
        self.out, self.used = {}, set()
        self.notes = defaultdict(list)
        self.info = self.read_info()
        self.textures = {n[len(TEX):-4] for n in self.pack.names if n.startswith(TEX) and n.endswith(".png")}
        if not self.textures: raise PackError("There are no Minecraft textures in this file.")
        self.drop_unreadable()
        self.generation = self.detect_generation()

    def read_info(self):
        try: info = self.pack.json("pack.mcmeta")["pack"]
        except (KeyError, TypeError, *UNREADABLE): info = None
        if isinstance(info, dict): return info
        self.notes["Repaired"].append("pack.mcmeta was missing or broken, so the description is lost")
        return {}

    @property
    def pack_format(self):
        try: return int(self.info.get("pack_format", 1))
        except (TypeError, ValueError): return 1

    def drop_unreadable(self):
        for name in sorted(self.textures):
            try: self.load(name)
            except UNREADABLE:
                self.textures.discard(name)
                self.notes["Damaged images skipped"].append(name)

    def detect_generation(self):
        """Which vanilla layout the pack was drawn for. pack_format alone lies: many 1.8 packs keep 1."""
        if not any(t.startswith(("blocks/", "items/")) for t in self.textures):
            if self.pack_format >= 4 or any(t.startswith(("block/", "item/")) for t in self.textures): return "1.14"
        if "gui/widgets" not in self.textures: return "1.8" if self.pack_format == 1 else "1.9"
        offhand = self.crop(self.sheet("gui/widgets", 256, 256), 53, 22, 29, 24, 256)
        return "1.9" if (offhand[..., 3] > 25).mean() > 0.25 else "1.8"

    # --- helpers

    def load(self, name):
        return self.pack.image(f"{TEX}{name}.png")

    def sheet(self, name, width, height):
        """Load at a whole multiple of the vanilla size. Old versions stretched any image over the vanilla layout."""
        px = self.load(name)
        s = -(-px.shape[1] // width)
        return scale(px, width * s, height * s)

    @staticmethod
    def crop(sheet, x, y, w, h, width):
        """Crop using vanilla coordinates on a sheet of any resolution."""
        s = sheet.shape[1] / width
        return sheet[round(y * s):round((y + h) * s), round(x * s):round((x + w) * s)]

    def in_target(self, name):
        return f"{TEX}{name}.png" in self.jar

    def put(self, name, px, source, animation=None):
        if not self.in_target(name): return self.notes["No such texture in the target version"].append(f"{source} -> {name}")

        # Metadata is read from the pack that owns the texture, so vanilla's (nine-slice, mipmaps) must travel along.
        path = f"{TEX}{name}.png.mcmeta"
        meta = self.jar.json(path) if path in self.jar else {}
        vanilla_animation = meta.pop("animation", None)
        if name.startswith(("block/", "item/")):
            px, animation = self.fit_sprite(name, px, animation, vanilla_animation)
            if animation is not None: meta["animation"] = animation
        elif name.startswith(READ_PER_PIXEL): px = scale(px, 256, 256)
        elif name.startswith(INVERTED_SPRITES): px = self.clear_black(px)

        self.out[f"{TEX}{name}.png"] = encode(px)
        self.used.add(source)
        if meta: self.out[path] = json.dumps(meta, indent=2).encode()

    def fit_sprite(self, name, px, animation, vanilla_animation):
        h, w = px.shape[:2]
        frames = h // w
        if animation is None and vanilla_animation is not None and frames > 1:
            listed = [f["index"] if isinstance(f, dict) else f for f in vanilla_animation.get("frames", [])]
            animation = vanilla_animation if all(i < frames for i in listed) else {}

        if frames < 2: animation = None
        if animation is not None: px, animation = px[:frames * w], self.clean_animation(animation, frames)
        elif h != w:
            px = px[:w] if h > w else scale(px, w, w)
            self.notes["Not square and not animated, first frame used"].append(name)

        # The smallest power of two in any texture limits the mipmaps of the whole block atlas.
        if name.startswith("block/"):
            side = 16
            while side < w: side *= 2
            px = scale(px, side, px.shape[0] // w * side)
        return px, animation

    @staticmethod
    def clean_animation(animation, frames):
        """Current versions refuse the whole texture over values that old ones let through."""
        def number(value, least):
            try: return max(least, int(value))
            except (TypeError, ValueError): return None

        def frame(entry):
            timed = isinstance(entry, dict)
            index = number(entry.get("index") if timed else entry, -1)
            if index is None or not 0 <= index < frames: return None
            time = number(entry.get("time"), 1) if timed else None
            return {"index": index, "time": time} if time else index

        out = {}
        if time := number(animation.get("frametime"), 1): out["frametime"] = time
        if str(animation.get("interpolate")).lower() == "true": out["interpolate"] = True
        listed = animation.get("frames")
        order = [f for f in map(frame, listed if isinstance(listed, list) else []) if f is not None]
        if order: out["frames"] = order
        return out

    @staticmethod
    def clear_black(px):
        """The game inverts what is behind these, so black is invisible there. Mods that draw them normally show a box."""
        out = px.copy()
        out[(px[..., :3] == 0).all(-1)] = 0
        return out

    def animation(self, name):
        path = f"{TEX}{name}.png.mcmeta"
        if path not in self.pack: return None
        try: animation = self.pack.json(path).get("animation")
        except (AttributeError, *UNREADABLE): return self.notes["Unreadable .mcmeta, vanilla animation used"].append(name)
        return animation if isinstance(animation, dict) else None

    # --- steps

    def run(self, progress=lambda done: None):
        steps = (
            self.port_blocks_and_items, self.port_strips, self.port_water, self.port_break_stages, self.port_beds, self.port_sign,
            self.port_entities, self.port_chests, self.port_armor, self.port_containers, self.port_sprites, self.port_creative_tabs,
            self.port_derived_widgets, self.port_title, self.port_panorama, self.port_grids, self.port_unchanged, self.port_optifine, self.port_meta, self.note_leftovers,
        )
        for i, step in enumerate(steps):
            step()
            progress((i + 1) / len(steps))

    def port_blocks_and_items(self):
        self.port_same_or_renamed("blocks", "block")
        self.port_same_or_renamed("items", "item")

    def port_same_or_renamed(self, old, new):
        for name in sorted(self.textures):
            folder, _, base = name.partition("/")
            if folder not in (old, new) or "/" in base: continue
            for target in self.renames[new].get(base, [base]):
                if self.in_target(f"{new}/{target}"):
                    self.put(f"{new}/{target}", self.load(name), name, self.animation(name))

    def port_strips(self):
        for base, count in (("clock", 64), ("compass", 32)):
            if f"items/{base}" not in self.textures: continue
            px = self.load(f"items/{base}")
            size = px.shape[1]
            frames = max(1, px.shape[0] // size)
            for i in range(count):
                frame = i * frames // count
                self.put(f"item/{base}_{i:02}", px[frame * size:(frame + 1) * size], f"items/{base}")

    def port_water(self):
        """Since 1.13 water is greyscale and tinted per biome, so coloured water would be multiplied twice."""
        for name in ("water_still", "water_flow", "water_overlay"):
            if f"blocks/{name}" not in self.textures: continue
            px = self.load(f"blocks/{name}").astype(float)
            grey = luminance(px)
            visible = grey[px[..., 3] > 0]
            mean = visible.mean() if visible.size else 0
            gain = min(255 / WATER_TINT_LUMINANCE, 0.9 * 255 / mean) if mean else 0
            px[..., :3] = np.clip(grey * gain, 0, 255)[..., None]
            self.put(f"block/{name}", px, f"blocks/{name}", self.animation(f"blocks/{name}"))
            self.notes["Recoloured"].append(f"{name}: greyscale, because the game now tints water per biome")

    def port_break_stages(self):
        """26.x has a second, alpha-blended set of cracks: darkening is black with alpha, lightening is white."""
        for i in range(10):
            source = f"block/destroy_stage_{i}"
            path = f"{TEX}{source}.png"
            if path not in self.out or not self.in_target(f"block/destroy_oit_stage_{i}"): continue
            px = decode(self.out[path]).astype(float)
            factor = np.where(px[..., 3] > 25, luminance(px) / 127.5, 1)
            result = np.zeros_like(px)
            result[..., :3] = np.where(factor > 1, 255, 0)[..., None]
            result[..., 3] = np.clip(np.abs(factor - 1), 0, 1) * 255
            self.put(f"block/destroy_oit_stage_{i}", result, next(n for n in (f"blocks/destroy_stage_{i}", source) if n in self.textures))

    def port_beds(self):
        """The 1.8 block textures fit the block-model beds of 26.x, once turned to face north."""
        parts = {f"blocks/bed_{p}_{face}" for p in ("feet", "head") for face in ("side", "end", "top")}
        if not parts <= self.textures or not self.in_target("block/red_bed_foot_east"): return
        side = {p: self.legs(self.sheet(f"blocks/bed_{p}_side", 16, 16)) for p in ("feet", "head")}
        end = {p: self.legs(self.sheet(f"blocks/bed_{p}_end", 16, 16)) for p in ("feet", "head")}
        for old, new in (("feet", "foot"), ("head", "head")):
            self.put(f"block/red_bed_{new}_east", side[old], f"blocks/bed_{old}_side")
            self.put(f"block/red_bed_{new}_west", side[old][:, ::-1], f"blocks/bed_{old}_side")
            self.put(f"block/red_bed_{new}_up", np.rot90(self.sheet(f"blocks/bed_{old}_top", 16, 16)), f"blocks/bed_{old}_top")
        self.put("block/red_bed_foot_south", end["feet"], "blocks/bed_feet_end")
        self.put("block/bed_head_north", end["head"], "blocks/bed_head_end")
        if "blocks/planks_oak" in self.textures: self.put("block/bed_down", self.load("blocks/planks_oak"), "blocks/planks_oak")
        self.notes["Red bed only"].append("old versions had one bed colour; the other 15 keep vanilla blankets with this pack's headboard")

    @staticmethod
    def legs(px):
        """The new model also samples the inner leg faces, which old bed textures left transparent."""
        s = px.shape[1] // 16
        out, row = px.copy(), slice(13 * s, 16 * s)
        columns = [px[row, c * s:(c + 3) * s] for c in (0, 13)]
        leg = next((c for c in columns if (c[..., 3] > 0).mean() > 0.5), None)
        if leg is None: return out
        for c in (0, 3, 7, 10, 13):
            area = out[row, c * s:(c + 3) * s]
            np.copyto(area, leg, where=area[..., 3:] == 0)
        return out

    def port_sign(self):
        if "entity/sign" not in self.textures or not self.in_target("block/oak_sign"): return
        px = self.sheet("entity/sign", 64, 32)
        s = px.shape[1] // 64
        out = np.zeros((32 * s, 32 * s, 4), np.uint8)
        # old (x, y), new (x, y), size
        for (ox, oy), (nx, ny), (w, h) in (
            ((2, 2), (0, 2), (24, 12)), ((28, 2), (0, 16), (24, 12)), ((2, 0), (0, 0), (24, 2)), ((26, 0), (0, 28), (24, 2)),
            ((26, 2), (24, 2), (2, 12)), ((0, 2), (24, 16), (2, 12)), ((2, 16), (28, 0), (2, 14)), ((4, 16), (30, 0), (2, 14)),
            ((6, 16), (28, 16), (2, 14)), ((0, 16), (30, 16), (2, 14)), ((4, 14), (28, 30), (2, 2)),
        ):
            out[ny * s:(ny + h) * s, nx * s:(nx + w) * s] = px[oy * s:(oy + h) * s, ox * s:(ox + w) * s]
        self.put("block/oak_sign", out, "entity/sign")

    def port_entities(self):
        for name, rule in self.entities["copy"].items():
            source = f"entity/{name}"
            if source not in self.textures: continue
            if f"entity/{rule.get('only_if_absent')}" in self.textures:
                self.used.add(source)
                continue
            for target in rule["to"]:
                if self.in_target(f"entity/{target}"): self.put(f"entity/{target}", self.fit(self.load(source), f"entity/{target}", rule), source)

        for name, reason in self.entities["skip"].items():
            if f"entity/{name}" in self.textures and self.generation != "1.14":
                self.used.add(f"entity/{name}")
                self.notes["Kept vanilla, the model changed"].append(f"{name}: {reason}")

    def fit(self, px, target, rule):
        vanilla = self.jar.image(f"{TEX}{target}.png")
        s = -(-px.shape[1] // vanilla.shape[1])
        width, height = vanilla.shape[1] * s, vanilla.shape[0] * s
        # Shorter sheets lack the parts that newer models added at the bottom.
        px = scale(px, width, min(height, round(px.shape[0] * width / px.shape[1])))
        px = np.vstack([px, np.zeros((height - px.shape[0], width, 4), np.uint8)])

        if rule.get("snout"): self.add_snout(px, px.shape[1] // 64)
        if rule.get("arrow"): self.mirror_arrow(px, px.shape[1] // 32)
        big = vanilla.repeat(s, 0).repeat(s, 1)
        for x, y, fw, fh in rule.get("fill", []):
            area = (slice(y * s, (y + fh) * s), slice(x * s, (x + fw) * s))
            np.copyto(px[area], big[area], where=px[area][..., 3:] == 0)
        return px

    @staticmethod
    def add_snout(px, s):
        """Cows gained a 6x3x1 snout box; it covers exactly the snout older packs painted on the face."""
        face = px[11 * s:14 * s, 7 * s:13 * s].copy()
        if (px[33 * s:37 * s, :16 * s, 3] > 0).any(): return
        px[34 * s:37 * s, 2 * s:8 * s] = face
        px[34 * s:37 * s, 1 * s:2 * s] = face[:, :s]
        px[34 * s:37 * s, 8 * s:9 * s] = face[:, -s:]
        px[34 * s:37 * s, 9 * s:15 * s] = face
        px[33 * s:34 * s, 2 * s:8 * s] = face[:s]
        px[33 * s:34 * s, 8 * s:14 * s] = face[-s:]

    @staticmethod
    def mirror_arrow(px, s):
        if (px[:5 * s, 16 * s:, 3] > 0).any(): return
        px[:5 * s, 16 * s:] = px[:5 * s, 15 * s::-1] if s == 1 else px[:5 * s, :16 * s][:, ::-1]
        px[5 * s:10 * s, 5 * s:10 * s] = px[5 * s:10 * s, :5 * s][:, ::-1]

    def port_chests(self):
        """1.15 turned the chest model upside down and split double chests in halves."""
        for kind in ("normal", "trapped", "christmas", "ender"):
            single, double = f"entity/chest/{kind}", f"entity/chest/{kind}_double"
            if single in self.textures and self.generation != "1.14" or double in self.textures and single in self.textures:
                self.put(single, self.unwrap_chest(self.sheet(single, 64, 64), 64, 14, 0, 14, 2, 0, 2), single)
            if double not in self.textures: continue
            px = self.sheet(double, 128, 64)
            self.put(f"{single}_left", self.unwrap_chest(px, 128, 30, 15, 15, 2, 1, 1), double)
            self.put(f"{single}_right", self.unwrap_chest(px, 128, 30, 0, 15, 2, 0, 1), double)

    @staticmethod
    def unwrap_chest(px, sheet_width, old_w, offset, w, old_lock, lock_offset, lock_w):
        s = px.shape[1] // sheet_width
        out = np.zeros((64 * s, 64 * s, 4), np.uint8)

        def move(nx, ny, ox, oy, bw, bh, turn):
            block = px[oy * s:(oy + bh) * s, ox * s:(ox + bw) * s]
            out[ny * s:(ny + bh) * s, nx * s:(nx + bw) * s] = block[::-1, ::-1] if turn else block[::-1]

        def box(v, d, h, width, old_width, off):
            # A half has no face where the two halves meet.
            whole, left_half = width == old_width, off > 0
            mirrored = old_width - width - off
            move(d, v, d + old_width + off, v, width, d, False)
            move(d + width, v, d + off, v, width, d, False)
            if whole or not left_half: move(0, v + d, 0, v + d, d, h, True)
            if whole or left_half: move(d + width, v + d, d + old_width, v + d, d, h, True)
            move(d, v + d, 2 * d + old_width + mirrored, v + d, width, h, True)
            move(2 * d + width, v + d, d + off, v + d, width, h, True)

        box(0, 14, 5, w, old_w, offset)
        box(19, 14, 10, w, old_w, offset)
        box(0, 1, 4, lock_w, old_lock, lock_offset)
        return out

    def port_armor(self):
        for old, new in self.entities["armor"].items():
            source = f"models/armor/{old}"
            if source in self.textures: self.put(f"entity/equipment/{new}", self.load(source), source)

    def port_containers(self):
        for name in sorted(self.textures):
            if not name.startswith("gui/container/") or not self.in_target(name): continue
            if name == "gui/container/villager" and self.generation != "1.14":
                self.used.add(name)
                self.notes["Kept vanilla, the layout changed"].append("villager trading screen: replaced by a wider one in 1.14")
                continue
            height, width = self.jar.image(f"{TEX}{name}.png").shape[:2]
            px = self.sheet(name, width, height)
            if self.generation == "1.8": self.update_container(name.rpartition("/")[2], px)
            self.put(name, px, name)
            if name == "gui/container/furnace":
                for twin in ("blast_furnace", "smoker"):
                    if f"gui/container/{twin}" not in self.textures: self.put(f"gui/container/{twin}", px, name)

    @staticmethod
    def update_container(name, px):
        """1.9 moved slots around to make room for the offhand and the brewing fuel."""
        s = px.shape[1] // 256

        def area(x, y, w, h): return slice(y * s, (y + h) * s), slice(x * s, (x + w) * s)

        def shift(x, y, w, h, dx, dy, background):
            block = px[area(x, y, w, h)].copy()
            px[area(x, y, w, h)] = px[background[1] * s, background[0] * s]
            px[area(x + dx, y + dy, w, h)] = block

        if name == "inventory":
            slot = px[area(7, 83, 18, 18)].copy()
            shift(76, 7, 3, 72, -3, 0, (82, 10))
            shift(86, 24, 76, 39, 10, -8, (82, 10))
            px[area(76, 61, 18, 18)] = slot
        elif name == "brewing_stand":
            shift(55, 44, 64, 27, 0, 5, (125, 40))
            px[area(55, 44, 64, 5)] = px[43 * s, 55 * s:119 * s]
            shift(63, 14, 14, 29, -2, 0, (50, 14))
            px[area(16, 16, 18, 18)] = px[area(78, 16, 18, 18)]
            px[area(17, 33, 16, 1)] = px[33 * s, 79 * s]  # the copied slot has pipes leaving its bottom edge
        elif name == "tab_inventory":
            shift(8, 5, 72, 46, 45, 0, (4, 8))
            px[area(34, 19, 18, 18)] = px[area(53, 5, 18, 18)]

    def port_sprites(self):
        """Since 1.20.2 the GUI sheets are cut into one file per sprite."""
        order = ["1.8", "1.9", "1.14"]
        sheets = {}
        for name, sprite in self.sprites.items():
            sheet = sprite["sheet"][:-4]
            if sheet not in self.textures or name in self.textures or not self.in_target(name): continue
            if order.index(sprite["since"]) > order.index(self.generation): continue
            size = 128 if sheet in ("particle/particles", "gui/container/stats_icons", "map/map_icons") else 256
            if sheet not in sheets: sheets[sheet] = self.sheet(sheet, size, size)
            px = self.crop(sheets[sheet], *sprite["rect"], size)
            # Blank where vanilla never was: the pack simply predates or ignores the sprite.
            if (sprite["since"] != "1.8" or sprite.get("late")) and not (px[..., 3] > 0).any(): continue
            self.put(name, px, sheet)

        if self.generation == "1.8" and "gui/icons" in self.textures:
            for part, y in (("background", 74), ("progress", 79)):
                self.put(f"gui/sprites/boss_bar/pink_{part}", self.crop(self.sheet("gui/icons", 256, 256), 0, y, 182, 5, 256), "gui/icons")

    def port_creative_tabs(self):
        """1.19.3 went from 6 tabs of 28px to 7 tabs of 26px."""
        source = "gui/container/creative_inventory/tabs"
        if source not in self.textures or self.generation == "1.14" and self.pack_format >= 12: return
        px = self.sheet(source, 256, 256)
        s = px.shape[1] // 256
        for y, state in ((0, "top_unselected"), (32, "top_selected"), (64, "bottom_unselected"), (96, "bottom_selected")):
            for i in range(7):
                tab = self.crop(px, 28 * min(i if i < 6 else 5, 5), y, 28, 32, 256)
                self.put(f"gui/sprites/container/creative_inventory/tab_{state}_{i + 1}", np.hstack([tab[:, :13 * s], tab[:, 15 * s:]]), source)

    def port_derived_widgets(self):
        """Sprites that used to be assembled by code from other parts of widgets.png."""
        if "gui/widgets" not in self.textures or self.generation == "1.14": return
        px = self.sheet("gui/widgets", 256, 256)
        s = px.shape[1] // 256
        track = self.crop(px, 0, 46, 200, 20, 256)
        for name in ("slider", "slider_highlighted"): self.put(f"gui/sprites/widget/{name}", track, "gui/widgets")
        for name, y in (("slider_handle", 66), ("slider_handle_highlighted", 86)):
            button = self.crop(px, 0, y, 200, 20, 256)
            self.put(f"gui/sprites/widget/{name}", np.hstack([button[:, :4 * s], button[:, -4 * s:]]), "gui/widgets")

        if self.generation != "1.8": return
        hotbar = self.crop(px, 0, 0, 182, 22, 256)
        slot = np.hstack([hotbar[:, :21 * s], hotbar[:, -s:]])
        for side, x in (("left", 0), ("right", 7)):
            out = np.zeros((24 * s, 29 * s, 4), np.uint8)
            out[s:23 * s, x * s:(x + 22) * s] = slot
            self.put(f"gui/sprites/hud/hotbar_offhand_{side}", out, "gui/widgets")
        self.notes["Built from the pack's own art"].append("offhand hotbar slot (the pack predates the offhand)")

    def port_title(self):
        source = "gui/title/minecraft"
        if source not in self.textures: return
        px = self.load(source)
        if px.shape[0] != px.shape[1]: return
        px = self.sheet(source, 256, 256)
        # The old sheet stores the logo as two 155x44 halves that the menu drew side by side, 274 wide in total.
        logo = np.hstack([self.crop(px, 0, 0, 155, 44, 256), self.crop(px, 0, 45, 119, 44, 256)])
        s = max(4, px.shape[1] // 256)
        image = Image.fromarray(logo).resize((256 * s, 44 * 256 * s // 274), Image.LANCZOS)
        out = Image.new("RGBA", (256 * s, 64 * s))
        out.paste(image, (0, (44 * s - image.height) // 2))
        self.put(source, np.array(out), source)

    def port_panorama(self):
        """The game refuses the whole pack unless all six sides are squares of one size."""
        sides = [f"gui/title/background/panorama_{i}" for i in range(6)]
        present = [s for s in sides if s in self.textures]
        if not present: return
        if len(present) < 6:
            self.used.update(present)
            return self.notes["Kept vanilla, files missing"].append(f"title screen panorama: the pack has {len(present)} of 6 sides")
        images = [self.load(s) for s in sides]
        size = max(px.shape[1] for px in images)
        for side, px in zip(sides, images): self.put(side, scale(px, size, size), side)

    def port_grids(self):
        def grid(source, columns, rows, names):
            if source not in self.textures: return
            px = self.sheet(source, columns, rows)
            h, w = px.shape[0] // rows, px.shape[1] // columns
            for i, name in enumerate(names): self.put(name, px[i // columns * h:(i // columns + 1) * h, i % columns * w:(i % columns + 1) * w], source)

        grid("environment/moon_phases", 4, 2, [f"environment/celestial/moon/{m}" for m in MOONS])
        grid("environment/sun", 1, 1, ["environment/celestial/sun"])
        grid("entity/explosion", 4, 4, [f"particle/explosion_{i}" for i in range(16)])

        if "entity/sweep" in self.textures:
            px = self.sheet("entity/sweep", 8, 2)
            h, w = px.shape[0] // 2, px.shape[1] // 4
            for i in range(8):
                out = np.zeros((w, w, 4), np.uint8)
                out[(w - h) // 2:(w + h) // 2] = px[i // 4 * h:(i // 4 + 1) * h, i % 4 * w:(i % 4 + 1) * w]
                self.put(f"particle/sweep_{i}", out, "entity/sweep")

        source = "painting/paintings_kristoffer_zetterstrand"
        if source in self.textures:
            px = self.sheet(source, 256, 256)
            for name, rect in self.entities["paintings"].items(): self.put(f"painting/{name}", self.crop(px, *rect, 256), source)

    def port_unchanged(self):
        for name in sorted(self.textures - self.used):
            if self.in_target(name) and f"{TEX}{name}.png" not in self.out: self.put(name, self.load(name), name, self.animation(name))

    def port_optifine(self):
        """Connected textures and skies need a mod (Continuity, OptiFine), which only read the optifine/ folder."""
        roots = ("assets/minecraft/mcpatcher/", "assets/minecraft/optifine/")
        files = sorted(n for n in self.pack.names if n.startswith(roots) and n.endswith((".png", ".properties", ".txt")))
        ctm_seen = set()
        for path in files:
            rest = path.split("/", 3)[3]
            if rest.startswith("ctm/") and path.endswith(".properties"): self.port_ctm(path, ctm_seen)
            elif not rest.startswith("ctm/"): self.copy_optifine(path, rest)
        if files: self.notes["Needs a mod"].append("custom sky, lightmap and connected glass were moved to optifine/; vanilla ignores them")

    def copy_optifine(self, path, rest):
        try: data = self.pack.read(path)
        except UNREADABLE: return self.notes["Damaged images skipped"].append(rest)
        if path.endswith(".properties"):
            source = re.compile(r"^(\s*source\s*=\s*)(.*?)(\s*)$", re.M)
            text = source.sub(lambda m: m[1] + clean_name(m[2]).replace("mcpatcher/", "optifine/") + m[3], data.decode("latin-1"))
            data = text.encode("latin-1")
        self.out["assets/minecraft/optifine/" + clean_name(rest)] = data

    def port_ctm(self, path, seen):
        folder, base = path.rpartition("/")[0], path.rpartition("/")[2][:-len(".properties")]
        properties = dict(re.findall(r"^\s*(\w+)\s*=\s*(.*?)\s*$", self.pack.read(path).decode("utf-8", "replace"), re.M))
        targets = self.renames["block"].get(base, [base])
        tiles = [f"{folder}/{i}.png" for i in range(47)]
        if properties.get("method") != "ctm" or not self.in_target(f"block/{targets[0]}") or not all(t in self.pack for t in tiles):
            return self.notes["Connected textures not converted"].append(path.split("/ctm/")[-1])
        # OptiFine used the first match, packs often ship leftovers of the same block.
        if targets[0] in seen: return self.notes["Duplicate connected textures dropped"].append(path.split("/ctm/")[-1])

        seen.add(targets[0])
        out = f"assets/minecraft/optifine/ctm/{targets[0]}/"
        for i, tile in enumerate(tiles): self.out[f"{out}{i}.png"] = self.pack.read(tile)
        self.out[f"{out}{targets[0]}.properties"] = f"method=ctm\nmatchTiles={targets[0]}\ntiles={CTM_FACES_TILES}\n".encode()

    def port_meta(self):
        version = self.jar.json("version.json")["pack_version"]
        major = version.get("resource_major", version.get("resource"))
        pack = {"description": plain_text(self.info.get("description", ""))}
        pack |= {"min_format": major, "max_format": major} if major >= 65 else {"pack_format": major}
        self.out["pack.mcmeta"] = json.dumps({"pack": pack}, indent=2, ensure_ascii=False).encode()
        if "pack.png" in self.pack: self.out["pack.png"] = self.pack.read("pack.png")

    def note_leftovers(self):
        for name in sorted(self.textures - self.used): self.notes["Not used by the target version"].append(name)
        other = {n.split("/")[2] for n in self.pack.names if n.startswith("assets/minecraft/") and n.count("/") > 2}
        for folder in sorted(other - {"textures", "mcpatcher", "optifine"}): self.notes["Folders not ported"].append(folder)

    def save(self, path):
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(self.out): z.writestr(name, self.out[name])

    def report(self):
        vanilla = [n for n in self.jar.names if n.startswith(TEX) and n.endswith(".png")]
        written = [n for n in self.out if n.startswith(TEX) and n.endswith(".png")]
        lines = [f"{len(written)} textures converted, out of {len(vanilla)} in the target version. The rest stay vanilla. Layout detected: {self.generation}.", ""]
        for title, items in self.notes.items():
            lines += [f"## {title} ({len(items)})", *(f"- {i}" for i in items), ""]
        return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pack")
    parser.add_argument("--jar", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--report")
    args = parser.parse_args()

    porter = Porter(args.pack, args.jar)
    porter.run()
    porter.save(args.out)
    if args.report: Path(args.report).write_text(porter.report(), encoding="utf-8")
    print(porter.report().split("\n")[0])
    for title, items in porter.notes.items(): print(f"  {title}: {len(items)}")


if __name__ == "__main__":
    main()
