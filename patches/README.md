# Patch history

These scripts record how this fork was built from upstream
`pickeld/baseus-cam-bridge` plus its open pull requests #2, #5 and #6.
They are not needed at runtime: the patched source is already committed in
this repository.

Main changes in this fork, in build order:

1. Merge upstream PR #6 (X1 Pro Dual lens demux and H.265) and PR #2
   (keepalive and DRW packet order), with the conflict in `handle_drw` resolved.
2. Connection and wake fixes: cloud PPCS wake action envelope, MQTT keepalive,
   `BASEUS_HOST_MAP`, longer command ACK budget, punch retries, unreliable
   heartbeats, ACK tolerance, clean video close, PPCS recovery and candidate
   limit, and no automatic camera reboot by default.
3. Streaming fixes: first-frame grace, stream reconnect, open-video keepalive,
   low-latency publisher, async still decode, and the newest-burst replay loop
   and disk cache.
4. Hub and account fixes: stale hub state cleanup, env-file watcher, and the
   token-protected PTZ/talkback control API and hub socket.
5. Test updates for the changed behaviour.

The tests in `tests/` cover the patched code and pass in the bridge image.
