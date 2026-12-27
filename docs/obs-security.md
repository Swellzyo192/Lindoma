# OBS integration: supported boundaries

The OBS Browser Source and OBS audio capture do not require Lindoma to control
OBS over WebSocket. Use audio capture to bring Lindoma output into a scene.

The legacy control adapter is experimental. It opens only direct loopback
connections, does not send an OBS password, and rejects configurations that
supply one. Leave authentication enabled in OBS; do not disable it to make the
legacy adapter connect. Successful setup of authenticated control requires a
future integration through an established OBS WebSocket v5 client (for example
`obsws-python`), using that library's supported authentication flow. Do not send
a password as an HTTP header. Remote control should stay disabled until a
supported authenticated, protected transport and live OBS acceptance tests exist.

The local legacy transport uses the modern `websockets.asyncio` client; if that
transport cannot be imported or fails to start it does not fall back to another
connection. Tests cover the boundary and the legacy response path with mocks only.
Scene control, event delivery, and authentication against a live OBS installation
have not been verified by those tests.
