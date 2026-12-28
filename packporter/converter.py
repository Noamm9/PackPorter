"""Turns dropped files into converted packs, without knowing about the window."""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import preview
from .game_jar import VERSION
from .port import PackError, Porter


@dataclass
class Job:
    source: Path
    status: str = "Waiting"
    details: str = ""
    picture: object = None
    output: Path = None
    failed: bool = field(default=False)

    @property
    def title(self):
        return re.sub("§.", "", self.source.stem if self.source.is_file() else self.source.name).strip(" !") or self.source.name


def is_pack_folder(path):
    return (path / "pack.mcmeta").is_file() or (path / "assets").is_dir()


def collect(paths):
    """A folder is either an unzipped pack or a place full of packs."""
    found = []
    for path in map(Path, paths):
        if path.is_dir() and not is_pack_folder(path): found += sorted(p for p in path.iterdir() if p.suffix.lower() == ".zip" or p.is_dir() and is_pack_folder(p))
        else: found.append(path)
    return found


def free_path(folder, stem):
    path, n = folder / f"{stem} [{VERSION}].zip", 2
    while path.exists():
        path = folder / f"{stem} [{VERSION}] ({n}).zip"
        n += 1
    return path


def convert(job, jar, folder, progress):
    porter = Porter(job.source, jar)
    try:
        if porter.generation == "1.14": raise PackError("This pack is already made for 1.13 or newer. Only packs for 1.8 to 1.12 can be converted.")
        porter.run(progress)
        target = folder or job.source.parent
        output = free_path(target, job.source.stem if job.source.is_file() else job.source.name)
        # Other programs should never see a half-written pack.
        partial = output.with_suffix(".part")
        porter.save(partial)
        os.replace(partial, output)
        job.output, job.details, job.picture = output, porter.report(), preview.draw(porter)
    finally:
        porter.pack.zip.close()
        porter.jar.zip.close()
