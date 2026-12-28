# PackPorter

Converts Minecraft 1.8.9 texture packs (1.8 to 1.12 in general) to 26.3. Drop a pack, or a folder full of packs, on the window
and get a new `.zip` next to the original.

- Textures are checked against the 26.3 game file, taken from your own Minecraft install or downloaded from Mojang.
  No Mojang files are included here.
- Art that no longer fits because the model changed (horses, villagers, rabbits and a few more) stays vanilla.
  The window lists everything that was skipped.
- Custom sky and connected glass are moved to `optifine/` and need a mod such as Continuity or OptiFine.

## Building

`.\build.ps1` makes `dist\PackPorter.exe`. It needs Python 3.12 or newer.

## Tests

Both need client jars from Mojang:

    .venv\Scripts\python -m tests.test_messy 1.8.9.jar 26.3.jar
    .venv\Scripts\python -m tests.selftest --old 1.8.9.jar --mid 1.12.2.jar --jar 26.3.jar
