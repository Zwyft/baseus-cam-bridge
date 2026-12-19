"""Keep a longer ACK budget for the video command.

xm_login restores the default budget (0.3 s x 6 = 1.8 s) in a finally block,
so the video command is sent to a camera that is still waking and is declared
dead before it can answer. The camera needs several seconds.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
if "OPEN_ACK_INTERVAL" in s:
    print("video ack budget: already applied")
    raise SystemExit(0)

s = s.replace(
    "LOGIN_ATTEMPTS = 2\n",
    "LOGIN_ATTEMPTS = 2\n"
    "# Video command budget: the waking camera is slow to acknowledge.\n"
    "OPEN_ACK_INTERVAL = float(__import__(\"os\").environ.get(\"BASEUS_OPEN_ACK_INTERVAL\", \"0.5\"))\n"
    "OPEN_ACK_ATTEMPTS = int(__import__(\"os\").environ.get(\"BASEUS_OPEN_ACK_ATTEMPTS\", \"24\"))\n",
    1,
)
old = "    finally:\n        session.set_ack_budget()\n"
new = ("    finally:\n"
       "        # Do not fall back to the 1.8 s default: the camera is still waking.\n"
       "        session.set_ack_budget(interval=OPEN_ACK_INTERVAL,\n"
       "                               max_attempts=OPEN_ACK_ATTEMPTS)\n")
if old not in s:
    raise SystemExit("pattern for the finally block not found")
s = s.replace(old, new, 1)
p.write_text(s)
print("video ack budget: applied")
