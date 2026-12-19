"""Group video acknowledgements the way the camera expects.

The camera sends video in bursts (four DRW packets per AV part). Sending one
0xD1 ACK per packet floods its Wi-Fi receive path; the camera then retransmits
old packets and its send window fills mid-frame. Drain the packets already
queued and send one grouped 0xD1 ACK for the batch instead.
"""
import pathlib

p = pathlib.Path("baseus_bridge/ppcs.py")
s = p.read_text()
marker = "# ACK batching: grouped 0xD1"
if marker in s:
    print("ack batching: already applied")
    raise SystemExit(0)

old_init = "        self._stash = None\n"
new_init = ("        self._stash = None\n"
            "        self._stash_queue: list[tuple[int, bytes]] = []\n")
if old_init not in s:
    raise SystemExit("UdpSession init anchor not found")
s = s.replace(old_init, new_init, 1)

anchor = "    def _accept_source(self, source, msg_type: int, payload: bytes) -> bool:\n"
if anchor in s:
    start = s.index(anchor)
else:
    start = s.index("    def recv(self, deadline: float) -> tuple[int, bytes]:\n")
end = s.index("    def wait_until_ready(self, timeout: float = 4.0) -> str:\n", start)
new = '''    def _accept_source(self, source, msg_type: int, payload: bytes) -> bool:
        if source == self._peer:
            return True
        # The camera may finish the handshake from a different port on the
        # same host/subnet; follow it only if it proves its DID.
        if (self._did_bytes and msg_type in (MSG_PUNCH, MSG_P2P_RDY)
                and payload[:20] == self._did_bytes
                and same_slash24(source[0], self._peer[0])):
            self._peer = source
            return True
        return False

    def _parse_packet(self, raw: bytes, source):
        try:
            msg_type, payload = parse_frame(protect(raw, self._key, decrypt=True))
        except PpcsError:
            return None
        if not self._accept_source(source, msg_type, payload):
            return None
        if msg_type not in self.peer_types:
            self.peer_types.append(msg_type)
        return msg_type, payload

    def _handle_control(self, msg_type: int, payload: bytes) -> None:
        if msg_type == MSG_DRW_ACK:
            channel, seqs = parse_ack(payload)
            self._send[channel].acknowledge(seqs)
        elif msg_type in (MSG_PUNCH, MSG_P2P_RDY) and self._did_bytes:
            # Keep answering punches after the handshake so the path stays up.
            if msg_type == MSG_PUNCH:
                self._write(frame(MSG_PUNCH, self._did_bytes))
            self._write(frame(MSG_P2P_RDY, self._did_bytes))
        elif msg_type == MSG_ALIVE:
            self._write(frame(MSG_ALIVE_ACK))
        elif msg_type == MSG_CLOSE:
            raise PpcsError("PPCS peer closed the session")

    def _feed_drw(self, payload: bytes):
        channel, seq, body = parse_data(payload)
        return channel, seq, self._receive[channel].feed(seq, body)

    def recv(self, deadline: float) -> tuple[int, bytes]:
        """Return (channel, in-order bytes) or raise ReceiveTimeout at ``deadline``."""
        if self._stash is not None:
            item, self._stash = self._stash, None
            return item
        if self._stash_queue:
            return self._stash_queue.pop(0)
        while self._clock() < deadline:
            now = self._clock()
            for window in self._send:
                for wire in window.retransmit(now, interval=self._ack_interval,
                                              max_attempts=self._ack_max_attempts):
                    self._write(wire)
            if now - self._last_alive >= 2:
                self._write(frame(MSG_ALIVE))
                self._last_alive = now
            self._socket.settimeout(max(0.001, min(0.1, deadline - now)))
            try:
                raw, source = self._socket.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError as exc:
                raise PpcsError("PPCS UDP receive failed") from exc
            parsed = self._parse_packet(raw, source)
            if parsed is None:
                continue
            msg_type, payload = parsed
            if msg_type != MSG_DRW:
                self._handle_control(msg_type, payload)
                continue
            channel, seq, chunk = self._feed_drw(payload)
            if channel != 1:
                self._write(ack_frame(channel, [seq]))
                if chunk:
                    return channel, chunk
                continue
            # ACK batching: grouped 0xD1. Drain packets already queued for
            # channel 1 and send one ACK for the whole batch.
            seqs = [seq]
            chunks = [chunk] if chunk else []
            drain_until = min(deadline, self._clock() + 0.008)
            while len(seqs) < 8 and self._clock() < drain_until:
                self._socket.settimeout(0.001)
                try:
                    raw2, source2 = self._socket.recvfrom(65535)
                except socket.timeout:
                    break
                except OSError:
                    break
                parsed2 = self._parse_packet(raw2, source2)
                if parsed2 is None:
                    continue
                msg_type2, payload2 = parsed2
                if msg_type2 != MSG_DRW:
                    self._handle_control(msg_type2, payload2)
                    continue
                channel2, seq2, chunk2 = self._feed_drw(payload2)
                if channel2 != 1:
                    self._write(ack_frame(channel2, [seq2]))
                    if chunk2:
                        self._stash_queue.append((channel2, chunk2))
                    continue
                if seq2 not in seqs:
                    seqs.append(seq2)
                if chunk2:
                    chunks.append(chunk2)
            self._write(ack_frame(1, seqs))
            if chunks:
                return 1, b"".join(chunks)
            if self._stash_queue:
                return self._stash_queue.pop(0)
        raise ReceiveTimeout("PPCS: data wait timed out")

'''
p.write_text(s[:start] + new + s[end:])
print("ack batching: applied")

t = pathlib.Path("tests/test_ppcs.py")
ts = t.read_text()
test_marker = "def test_session_groups_video_acks():"
if test_marker not in ts:
    test = '''

def test_session_groups_video_acks():
    """ACK batching: four queued video packets produce one grouped 0xD1 ACK."""
    peer = (LAN, 55555)
    sock = FakeSock([(data_frame(1, i, b"x"), peer) for i in range(4)])

    class SlowClock:
        def __init__(self):
            self.now = 1000.0

        def __call__(self):
            self.now += 0.0001
            return self.now

    session = UdpSession(sock, peer, b"", did=DID, clock=SlowClock())
    assert session.recv(2000.0) == (1, b"xxxx")
    acks = []
    for addr, data in sock.sent:
        if addr != peer:
            continue
        typ, payload = parse_frame(data)
        if typ == 0xD1:
            acks.append(ppcs.parse_ack(payload))
    assert acks == [(1, (0, 1, 2, 3))]
'''
    t.write_text(ts + test)
    print("ack batching: test added")
else:
    print("ack batching: test already there")
