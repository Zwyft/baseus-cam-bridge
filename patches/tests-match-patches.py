"""Two upstream tests still assert the behaviour our patches replaced.

- ack-tolerance.py drops a command that used up its retries instead of raising
  PpcsError, so the budget test must not expect an exception.
- video-ack-budget.py leaves 0.5 s / 24 attempts in the window after login, so
  the login test must not expect an empty budget.

This keeps the bridge suite green after every build.sh run.
"""
import pathlib

ppcs = pathlib.Path("tests/test_ppcs.py")
s = ppcs.read_text()

old_ppcs = '''def test_send_window_default_budget_exhausts_and_same_index_retry_resets():
    win = SendWindow(0)
    win.queue(b"login", 0.0)
    for t in (0.4, 0.8, 1.2, 1.6, 2.0):  # 1 send + 5 resends = 6 attempts
        win.retransmit(t)
    with pytest.raises(PpcsError, match="retries exhausted"):
        win.retransmit(2.4)
    assert len(win.retry_unacked(2.4)) == 1
    win.retransmit(5.0, interval=0.5, max_attempts=16)  # longer login budget survives
    assert win.acknowledge([0]) == 1 and win.pending_count() == 0
'''

new_ppcs = '''def test_send_window_default_budget_drops_the_command_without_raising():
    """ack-tolerance.py: a command with no answer is abandoned, not fatal.

    The camera can stream video while ignoring our commands, so running out of
    retries must not close the session.
    """
    win = SendWindow(0)
    win.queue(b"login", 0.0)
    for t in (0.4, 0.8, 1.2, 1.6, 2.0):  # 1 send + 5 resends = 6 attempts
        win.retransmit(t)
    # The sixth attempt used up the budget: the command is dropped, nothing
    # is raised, and the window keeps working.
    win.retransmit(2.4)
    assert win.pending_count() == 0
    assert len(win.retry_unacked(2.4)) == 0
    win.queue(b"next", 3.0)
    assert len(win.retransmit(3.4)) == 1
'''

if "ack-tolerance.py: a command with no answer" in s:
    print("tests-match: ppcs test already updated")
elif old_ppcs in s:
    ppcs.write_text(s.replace(old_ppcs, new_ppcs, 1))
    print("tests-match: ppcs test updated")
else:
    raise SystemExit("ppcs test anchor not found")

p2p = pathlib.Path("tests/test_cloud_p2p.py")
s = p2p.read_text()

old_p2p = "    assert session.budget == {}  # restored to default after login\n"
new_p2p = (
    "    # video-ack-budget.py: login restores the patched default budget\n"
    "    # instead of clearing it.\n"
    "    assert session.budget == {\"interval\": 0.5, \"max_attempts\": 24}\n"
)

if "video-ack-budget.py: login restores" in s:
    print("tests-match: login budget test already updated")
elif old_p2p in s:
    p2p.write_text(s.replace(old_p2p, new_p2p, 1))
    print("tests-match: login budget test updated")
else:
    raise SystemExit("login budget anchor not found")
