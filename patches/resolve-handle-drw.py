"""Resolve the one conflict both upstream PRs touch: CameraBridge.handle_drw.

The replacement text is the resolution that PR 6 documents.
"""
import pathlib

p = pathlib.Path("baseus_bridge/bridge.py")
s = p.read_text()
if "<<<<<<<" not in s:
    print("handle_drw: no conflict to resolve")
    raise SystemExit(0)

start = s.index("<<<<<<<")
end = s.index(">>>>>>>", start)
end = s.index("\n", end) + 1
resolved = (
    "                for chunk in self.reorder.feed(pkt._cmd_idx, raw):\n"
    "                    for frame in self.reasm.feed_frames(chunk):\n"
    "                        if self.on_frame is not None:\n"
    "                            self.on_frame(frame)\n"
    "                        else:\n"
    "                            self.out.write(frame.data)\n"
    "                if self.on_frame is None:\n"
    "                    self.out.flush()\n"
)
p.write_text(s[:start] + resolved + s[end:])
print("handle_drw: conflict resolved")
