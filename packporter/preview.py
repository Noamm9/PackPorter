"""A small before/after picture: vanilla on top, the converted pack below."""
import numpy as np
from PIL import Image

from .port import TEX, decode

CELL, GAP = 48, 6
TILES = (
    "block/stone", "block/oak_planks", "block/diamond_ore", "block/gold_block", "block/bricks", "item/diamond_sword",
    "item/diamond_pickaxe", "item/bow", "item/golden_apple", "item/ender_pearl", "item/diamond_chestplate",
)
HOTBAR = "gui/sprites/hud/hotbar"
WIDTH = len(TILES) * (CELL + GAP) - GAP


def draw(porter):
    hotbar_height = round(WIDTH * 22 / 182)
    row = CELL + GAP + hotbar_height
    picture = Image.new("RGBA", (WIDTH, row * 2 + GAP * 3))
    for i, original in enumerate((True, False)):
        top = i * (row + GAP * 3)
        for column, name in enumerate(TILES): picture.alpha_composite(tile(porter, name, original), (column * (CELL + GAP), top))
        hotbar = Image.fromarray(texture(porter, HOTBAR, original)).resize((WIDTH, hotbar_height), Image.NEAREST)
        picture.alpha_composite(hotbar, (0, top + CELL + GAP))
    return picture


def texture(porter, name, original):
    path = f"{TEX}{name}.png"
    return porter.jar.image(path) if original or path not in porter.out else decode(porter.out[path])


def tile(porter, name, original):
    px = texture(porter, name, original)
    side = px.shape[1]
    return Image.fromarray(np.ascontiguousarray(px[:side])).resize((CELL, CELL), Image.NEAREST if side <= CELL else Image.LANCZOS)
