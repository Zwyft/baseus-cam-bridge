"""Keep room for the mapped LAN address in the PPCS punch candidate list.

The camera announces up to six addresses, each expanded to a 7-port window
(42 entries).  The mapped LAN address is then added on the same port, but the
old 42-entry cap dropped it.  Keep room for both.
"""
import pathlib

p = pathlib.Path("baseus_bridge/ppcs.py")
s = p.read_text()
old = "MAX_CANDIDATES = 42"
new = "MAX_CANDIDATES = 64"
if new in s:
    print("candidate limit: already applied")
elif old not in s:
    raise SystemExit("MAX_CANDIDATES anchor not found")
else:
    p.write_text(s.replace(old, new, 1))
    print("candidate limit: applied")
