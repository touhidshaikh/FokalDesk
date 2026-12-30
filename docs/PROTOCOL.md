# FokalDesk protocol, version 1

Anyone may implement this protocol, in any program and under any licence.

Runs over any ordered byte stream: TCP port 47110 on the phone, the same port through adb, or USB accessory bulk endpoints. The phone listens and advertises `_fokaldesk._tcp`. Integers are big-endian.

## Handshake

Plain messages are `u32 length` + JSON, at most 4096 bytes. `pk` is an uncompressed P-256 point, `n` a 16-byte nonce, both base64.

| | Message |
|---|---|
| PC | `{"t":"who","id"}` |
| phone | `{"t":"who","id","known"}` |
| PC | `{"t":"hello","v":1,"id","name","mode":"pair" or "session","commit"}` with commit = SHA256(pkA ‖ nA) |
| phone | `{"t":"hello","id","name","pk","n"}` |
| PC | `{"t":"reveal","pk","n"}`; the phone checks it against the commitment |

- **Transcript** T = SHA256("fokaldesk/1" ‖ mode, idPC, idPhone, pkPC, pkPhone, nPC, nPhone), each prefixed with its u32 length.
- **Z** = ECDH(ephemeral keys).
- **Pairing**: both screens show SHA256("sas" ‖ T) as 6 digits. The commitment stops an interceptor from searching for keys that give a matching code, so each attempt succeeds with probability 1 in 1,000,000. After both people confirm, both store PSK = HKDF(Z, T, "psk").
- **Session**: the input key is Z ‖ PSK. A party without the PSK cannot compute the keys, which authenticates both sides, and past sessions stay secret if a PSK leaks later.
- Keys: HKDF-SHA256(key, salt = T, info = "pc->phone" / "phone->pc"). Each side then sends `{"t":"ok"}` encrypted.

`known` and the ids are unauthenticated and only choose a key. A false "known" can at worst cause a visible pairing request.

## Records

`u32 length` + AES-256-GCM ciphertext. The nonce is a per-direction counter from 0; the first plaintext byte is the type. Any failure closes the connection.

| Type | Body |
|---|---|
| 1 JSON | control messages |
| 2 config | `{"codec":"h264" or "hevc","width","height"}`, resets the decoder |
| 3 video | u64 time in µs, u8 flags (1 = key frame), Annex B data; key frames carry parameter sets |
| 4 audio | u64 time in µs, 48 kHz mono s16le |

Times use the phone's monotonic clock. The PC sends `ping {ts}` every second; `pong {ts, now}` gives the clock offset used for lip sync.

**Settings sync.** The PC holds the settings. On connection and after every change it sends `camera` and `settings` (which also lists the PC's microphones). A phone asks for a change with `set {key, value}`; the PC accepts only the keys and ranges in `REMOTE` (`settings.py`) and ignores the rest. The phone keeps its own value for 0.9 s after a touch, then sends `sync` to receive the final state. Changes made while disconnected are sent once at the next connection. A camera cut made on the phone is kept through a lost connection and repeated to the PC.

**Plans.** `caps` may carry `pro` and `limits` (`{"height","fps","manual"}`). The PC only shows them. The phone applies them itself, by sending a smaller picture than asked for.

**Live streams.** A PC must refuse `cmd live` from a phone: going public takes a person at the PC.

**PC to phone:** start, stop, camera, mic, keyframe, record, state, settings, prompter, prompt, ping, bye.
**Phone to PC:** caps, status, cmd, set, sync, saved, error, pong.

## USB accessory mode

Bulk reads finish only on a short packet or a full buffer, and Android sends no zero-length packets. Writers therefore split data so that every transfer is exactly 16,384 bytes or not a multiple of 512.
