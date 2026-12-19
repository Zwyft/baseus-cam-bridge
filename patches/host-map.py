"""Correct a LAN address the Baseus cloud reports wrongly.

BASEUS_HOST_MAP="slug=ip,slug=ip" or BASEUS_FORCE_HOST=ip for every camera.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud.py")
s = p.read_text()
if "_apply_host_map" in s:
    print("host map: already applied")
    raise SystemExit(0)

helper = """

def _apply_host_map(cams):
    import os as _os
    forced = (_os.environ.get("BASEUS_FORCE_HOST") or "").strip()
    pairs = {}
    for part in (_os.environ.get("BASEUS_HOST_MAP") or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip():
                pairs[k.strip()] = v.strip()
    for cam in cams:
        new = pairs.get(cam.slug) or forced
        if new:
            cam.host = new
    return cams

"""
idx = s.index("\ndef slugify")
s = s[:idx] + helper + s[idx:]
s = s.replace("return cams", "return _apply_host_map(cams)")
s = s.replace(
    "        if new:\n            cam.host = new\n    return _apply_host_map(cams)\n",
    "        if new:\n            cam.host = new\n    return cams\n",
    1,
)
p.write_text(s)
print("host map: applied")
