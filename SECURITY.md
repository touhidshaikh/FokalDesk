# Security

Please report problems privately: on GitHub, open the **Security** tab and choose **Report a vulnerability**. You will get an answer, and credit if you want it.

Especially interesting:

- anything that lets someone on the network connect, listen in, or change settings without pairing (`pc/fokaldesk/proto.py`, `docs/PROTOCOL.md`)
- a phone that can do more on the PC than `REMOTE` in `settings.py` and `Engine.do` allow
- secrets that stay visible in strict mode, or stream keys that end up in a log, backup or recording
- a plugin that runs without being turned on
