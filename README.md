# Torii HTTP reads for the Makoto Iroha client

The `iroha` Kamotsu library implements the bounded Torii HTTP GET operations used by the native Iroha 3 peer. The `torii_http` module fetches Norito entities for both the epoch-boundary finality bundle and authenticated ledger reads. It uses Makoto's native TCP and verified TLS host calls, the `httparse` response parser and the `itoa` decimal formatter.

## Use

Check out the three packages as sibling directories and add `iroha = { path = "../iroha" }` to the consuming application's `[dependencies]`. Declare `io = true` under `[capabilities]`.

`torii_http::get` takes an origin, an origin-relative request target, optional caller-signed account request headers, and the caller's destination buffer. Pass the used byte length alongside each input. Header lines must use the `X-Iroha-` namespace and end with CRLF. An empty set of headers performs an unsigned request. Signed requests require HTTPS or a literal local endpoint at `127.0.0.1` or `[::1]`.

The call makes one HTTP/1.1 request. It accepts status 200 and media type `application/x-norito`, with either Content-Length or chunked transfer coding. The destination capacity bounds both forms. The header bound is 16 KiB. HTTPS uses certificate and hostname verification. On success, the return value is the number of entity bytes in the destination. Use the response only on success and verify its ledger commitments before consuming it.

`torii_http::height_path` appends a nonzero `u64` in decimal to a route prefix. It accepts a caller-provided destination and returns the end offset.

## Compare with Rust

From an Iroha Rust checkout, build the Rust client and run the comparison with the digest-pinned sibling packages and the checked-native Makoto compiler. The target host must provide the native HTTP/TLS runtime required by that compiler.

```sh
cargo build --locked -p iroha --lib
"$KAMOTSU" --package "$MAKOTO_IROHA" test --native
python3 "$MAKOTO_IROHA/conformance/check.py" --deps target/debug/deps --kamotsu "$KAMOTSU"
```

The comparison sends both clients to loopback fixtures and checks the actual response bytes and status handling against Rust's `iroha::http::PublicHttpClient`. It exercises fixed and fragmented chunked responses, empty responses, exact and excessive lengths, truncation, redirect refusal and error statuses. Separate Makoto checks exercise credential origin restriction, signed header transmission and refusal of an unexpected media type.

[Apache License 2.0](LICENSE)
