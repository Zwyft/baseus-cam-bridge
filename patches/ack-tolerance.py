"""A late acknowledgement must not close a working session.

The camera streams video but sometimes never acknowledges our commands. The
old code raised "ACK retries exhausted" and dropped the whole session. Now the
command is abandoned after its retries and the session keeps running.
"""
import pathlib

p = pathlib.Path("baseus_bridge/ppcs.py")
s = p.read_text()
if "abandoned" in s:
    print("ack tolerance: already applied")
    raise SystemExit(0)

old = """    def retransmit(self, now: float, *, interval: float = 0.3, max_attempts: int = 6) -> list[bytes]:
        due = [item for item in self._pending.values() if now - item[1] >= interval]
        if any(item[2] >= max_attempts for item in due):
            raise PpcsError("PPCS ACK retries exhausted")
        for item in due:
            item[1] = now
            item[2] += 1
        return [item[0] for item in due]
"""
new = """    def retransmit(self, now: float, *, interval: float = 0.3, max_attempts: int = 6) -> list[bytes]:
        # Commands the camera never acknowledges are abandoned, not fatal: the
        # camera can stream video while ignoring them.
        for seq in [s for s, item in self._pending.items() if item[2] >= max_attempts]:
            del self._pending[seq]
        due = [item for item in self._pending.values() if now - item[1] >= interval]
        for item in due:
            item[1] = now
            item[2] += 1
        return [item[0] for item in due]
"""
if old not in s:
    raise SystemExit("retransmit block not found")
p.write_text(s.replace(old, new, 1))
print("ack tolerance: applied")
