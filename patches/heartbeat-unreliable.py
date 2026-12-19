"""Do not let a missing keep-alive acknowledgement kill the session.

The first heartbeat is sent 3 s after the video starts. It went through the
reliable window, so an unacknowledged heartbeat raised "ACK retries exhausted"
and closed the session at about 2.5-3 s - exactly when video stopped.
"""
import pathlib

p = pathlib.Path("baseus_bridge/ppcs.py")
s = p.read_text()
if "send_unreliable" in s:
    print("heartbeat: already applied")
    raise SystemExit(0)

anchor = ("    def set_ack_budget(self, *, interval: float = 0.3, max_attempts: int = 6) -> None:\n")
helper = '''    def send_unreliable(self, channel: int, data: bytes) -> None:
        """Send without tracking it; a keep-alive must not close the session."""
        window = self._send[channel]
        for start in range(0, len(data), 1024):
            seq = window.next_sequence
            window.next_sequence = (seq + 1) & 65535
            self._write(data_frame(channel, seq, data[start:start + 1024]))

'''
if anchor not in s:
    raise SystemExit("UdpSession anchor not found")
s = s.replace(anchor, helper + anchor, 1)
p.write_text(s)

q = pathlib.Path("baseus_bridge/cloud_p2p.py")
t = q.read_text()
old = "            session.send(0, P.build_command(P.CMD_HEARTBEAT, b\"\", model=0xE0))\n"
new = "            session.send_unreliable(0, P.build_command(P.CMD_HEARTBEAT, b\"\", model=0xE0))\n"
if old not in t:
    raise SystemExit("heartbeat send not found")
q.write_text(t.replace(old, new, 1))
print("heartbeat: applied")
