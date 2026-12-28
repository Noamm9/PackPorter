"""Find the Minecraft jar the port is checked against, or download it from Mojang."""
import hashlib
import json
import os
import urllib.request
import zipfile
from pathlib import Path

VERSION = "26.3"
MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
APPDATA = Path(os.environ.get("APPDATA", Path.home()))
CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PackPorter" / f"{VERSION}.jar"
CANDIDATES = (
    APPDATA / ".minecraft/versions" / VERSION / f"{VERSION}.jar",
    APPDATA / "PrismLauncher/libraries/com/mojang/minecraft" / VERSION / f"minecraft-{VERSION}-client.jar",
    APPDATA / "ModrinthApp/meta/versions" / VERSION / f"{VERSION}.jar",
    CACHE,
)


def is_game(path):
    try:
        with zipfile.ZipFile(path) as z: return json.loads(z.read("version.json"))["id"] == VERSION
    except (OSError, KeyError, ValueError, zipfile.BadZipFile): return False


def find():
    return next((p for p in CANDIDATES if is_game(p)), None)


def open_url(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "PackPorter"}), timeout=30)


def fetch_json(url):
    with open_url(url) as response: return json.load(response)


def download(progress=lambda done: None):
    url = next(v["url"] for v in fetch_json(MANIFEST)["versions"] if v["id"] == VERSION)
    client = fetch_json(url)["downloads"]["client"]
    data = bytearray()
    with open_url(client["url"]) as response:
        while chunk := response.read(1 << 18):
            data += chunk
            progress(len(data) / client["size"])
    if hashlib.sha1(data).hexdigest() != client["sha1"]: raise OSError("The download was damaged, please try again.")

    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_bytes(data)
    return CACHE
