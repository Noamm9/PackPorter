"""Port vanilla itself and compare with what Mojang shipped.

usage: python -m tests.selftest --old 1.8.9.jar --mid 1.12.2.jar --jar TARGET.jar

Only art Mojang never redrew can match exactly, so the numbers are a floor. A drop after editing port.py or data/ is a bug.
"""
import argparse
import io
import json
import tempfile
import zipfile
from pathlib import Path

import numpy as np

from packporter.port import TEX, Porter, Zip, decode


def as_pack(jar, path):
    with zipfile.ZipFile(jar) as source, zipfile.ZipFile(path, "w") as z:
        for n in source.namelist():
            if n.startswith(TEX): z.writestr(n, source.read(n))
        z.writestr("pack.mcmeta", json.dumps({"pack": {"pack_format": 1, "description": "vanilla"}}))
    return path


def difference(a, b):
    if a.shape != b.shape: return 1.0
    visible = (a[..., 3] > 0) | (b[..., 3] > 0)
    return float(((a != b).any(-1) & visible).sum() / max(1, visible.sum()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("old", "mid", "jar"): parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    failures = []

    with tempfile.TemporaryDirectory() as folder:
        for label, jar, generation in (("1.8 layout", args.old, "1.8"), ("1.9 layout", args.mid, "1.9")):
            porter = Porter(as_pack(jar, Path(folder) / f"{generation}.zip"), args.jar)
            if porter.generation != generation: failures.append(f"{label} detected as {porter.generation}")
            porter.run()
            scores = {n: difference(decode(d), porter.jar.image(n)) for n, d in porter.out.items() if n.endswith(".png") and n.startswith(TEX)}
            exact = sum(s == 0 for s in scores.values())
            sprites = {n: s for n, s in scores.items() if "/gui/sprites/" in n}
            print(f"{label}: {len(scores)} textures, {exact} pixel-identical; GUI sprites {sum(s == 0 for s in sprites.values())}/{len(sprites)}")
            porter.pack.zip.close()

            if generation != "1.8": continue
            mid = Zip(args.mid)
            for name in ("inventory", "brewing_stand", "creative_inventory/tab_inventory"):
                path = f"{TEX}gui/container/{name}.png"
                ours, theirs = decode(porter.out[path])[:166, :176], mid.image(path)[:166, :176]
                if name == "brewing_stand": ours[16:50, 16:80] = theirs[16:50, 16:80]  # the fuel coil has no 1.8 counterpart
                score = difference(ours, theirs)
                print(f"  {name} moved to the 1.9 layout: {score:.1%} differs")
                if score > 0.01: failures.append(name)

    if failures: raise SystemExit(f"FAILED: {failures}")
    print("ok")


if __name__ == "__main__":
    main()
