# Torii ledger reads for the Makoto Iroha client

The `iroha` Kamotsu library implements bounded Torii ledger reads used by the native Iroha 3 peer. The `torii_http` module fetches Norito entities for both the epoch-boundary finality bundle and authenticated ledger reads. The `definition_query` module encodes a signed `FindAssetDefinitionById` for the `/v1/query` endpoint and extracts the returned asset definition in its original compact Norito encoding. The transport uses Makoto's native TCP and verified TLS host calls, the `httparse` response parser and the `itoa` decimal formatter.

## Use

Populate the sibling packages pinned in the Makoto library catalog and add `iroha = { path = "../iroha" }` to the consuming application's `[dependencies]`. Declare `io = true` under `[capabilities]`.

`torii_http::get` takes an origin, an origin-relative request target, optional caller-signed account request headers, and the caller's destination buffer. Pass the used byte length alongside each input. Header lines must use the `X-Iroha-` namespace and end with CRLF. An empty set of headers performs an unsigned request. Signed requests require HTTPS or a literal local endpoint at `127.0.0.1` or `[::1]`.

`torii_http::get_response` accepts the same two buffers as `get_split` and requires nonempty signed account request headers. A valid HTTP 200 returns the complete bounded Norito entity and its length. A well-framed HTTP 400 through 599 returns `Reply { status, used: 0 }` immediately after the headers, preserving both buffers. All other statuses return `None`. Each request closes its connection.

`get` and `get_split` make one HTTP/1.1 request each. They accept status 200 and media type `application/x-norito`, with either Content-Length or chunked transfer coding. The destination capacity bounds both forms. `get_split` reads into two consecutive caller-supplied buffers when a complete entity exceeds the largest single scratch allocation. One HTTP chunk can cross the join. The header bound is 16 KiB. HTTPS uses certificate and hostname verification. On success, the return value is the number of entity bytes in the destination. Use the response only on success and verify its ledger commitments before consuming it.

`torii_http::height_path` appends a nonzero `u64` in decimal to a route prefix. It accepts a caller-provided destination and returns the end offset.

To look up a definition, use `definition_query::encode` with the certified genesis network hash, reader seed, UUID, creation time, TTL and fresh one-shot nonce. Send the generated request to `/v1/query` using `torii_http::post`. `definition_query::original` verifies the response frame, singular result variant, field boundaries and requested UUID and returns the span of the complete definition. Its caller can bind the original bytes to the asset row in a certified World snapshot.

Use `parameters_query::encode` and `parameters_query::original` to fetch the complete bare `Parameters` value from the same signed endpoint. Match its semantic value hash to the predecessor World’s `world.parameters` cell before consuming its fee rates.

`asset_query::encode` signs `FindAssetById` for a global holding, using the requested account's Ed25519 public key and the asset definition UUID. Send the request with `torii_http::post_response` and pass its HTTP status and byte count to `asset_query::decode`. A 200 response must contain the requested asset and a canonical `Quantity`. A 404 must carry the native `query_asset_not_found` envelope with the same global asset ID. Different selectors, authorization errors and malformed envelopes fail the read. Confirm a returned quantity or missing holding against `world.assets` in the corresponding certified World before applying it.

The SDK encodes signed Rust `FindRoles` and `FindPermissionsByAccountId` requests byte for byte. Its response reader accepts one complete full-value column with an exhausted cursor. The stock public `POST /v1/query` admission policy excludes these iterable queries. The roles collection omits permission epochs, and the account permissions collection reports effective grants. The Makoto observer therefore reconstructs direct grants and registered roles from historical signed blocks and authenticates the resulting originals against the certified World.

Use `state_rows_query::fetch` for a single exact row of the current certified Global keyed State. Supply the requested height (at least two), table name, complete bare key, genesis hash, reader seed, fresh 12-byte nonce and Unix timestamp in milliseconds. The signed JSON POST binds the selector to the network, route, body digest, timestamp and nonce. Its result is the original Norito frame, up to 32 MiB. Verify the result against the independently certified block, selected schema and exact key before interpreting presence or absence. A cell uses an empty key.

## Compare with Rust

From an Iroha Rust checkout, build the Rust client and run the comparison with the digest-pinned sibling packages and the checked-native Makoto compiler. The target host must provide the native HTTP/TLS runtime required by that compiler.

```sh
cargo build --locked -p iroha --lib
"$KAMOTSU" --package "$MAKOTO_IROHA" test --native
python3 "$MAKOTO_IROHA/conformance/check.py" --deps target/debug/deps --kamotsu "$KAMOTSU"
python3 "$MAKOTO_IROHA/conformance/check_query.py" --deps target/debug/deps --kamotsu "$KAMOTSU"
python3 "$MAKOTO_IROHA/conformance/check_authority.py" --deps target/debug/deps --kamotsu "$KAMOTSU"
python3 "$MAKOTO_IROHA/conformance/check_state_rows.py" --deps target/debug/deps --kamotsu "$KAMOTSU"
```

The comparison sends both clients to loopback fixtures and checks the actual response bytes and status handling against Rust's `iroha::http::PublicHttpClient`. It exercises fixed and fragmented chunked responses, empty responses, exact and excessive lengths, truncation, redirect refusal and error statuses. Separate Makoto checks exercise credential origin restriction, signed header transmission, segmented bodies, signed-body POSTs and refusal of an unexpected media type. The typed query comparison independently generates Ed25519 requests in Rust and compares the complete versioned wires, the asset definition and Parameters originals, quantities and typed asset absence responses. The comparison covers mismatched account and definition IDs, HTTP status, error code, truncation and response corruption.

[Apache License 2.0](LICENSE)

## Authenticated block stream

`torii_http::stream_block` accepts an origin, canonical request authentication headers for `GET /v1/blocks/stream`, a nonzero starting height, and a caller-owned response buffer. The client negotiates `iroha-norito-v1`, sends a masked canonical Norito subscription, reads one complete original `BlockMessage`, and closes. A caller can validate and persist that block before requesting the next height. A verified TLS origin or a literal loopback origin is required.

`StreamReply.state` distinguishes a complete `Block`, an HTTP refusal, a peer close, a transport failure, a protocol failure and insufficient capacity. `code` carries the HTTP status or WebSocket close code where available. Stock Torii can close with 1008 when authorization changes or 1013 when serving capacity is unavailable. Only `Block` has usable output bytes. The producer owns authorization and backpressure decisions.

For continuous catch-up, use `idle_stream` and `open_blocks` with a newly signed upgrade for the first missing height. A successful open returns `None`. Call `next_block` once per successive height. The same connection carries each complete message, including any interleaved ping frames. Verify the block, its certificate and checkpoint ancestry before advancing durable history. A refused or interrupted read releases the socket and returns zero usable bytes. Reconnect using fresh headers at the first height still missing. Call `close_blocks` on shutdown. An active stream tracks a single ordered subscription and is owned by one caller.

The independent socket fixture in `conformance/check_block_stream.py` compares subscriptions to the stock Rust encoder and exercises fragments, masking, upgrade refusals and control frames against the checked-native client. Persistent cases exercise two messages on one connection, retry from a partially received height, revoked permission, a capacity close and a mismatched height.
