//! Issue one stock signed State row request and supply an original Rust response on loopback.
use std::{env, fs, path::Path};

use iroha::{
    client::Client,
    config::Config,
    crypto::{Algorithm, ExposedPrivateKey, Hash, HashOf, KeyPair, PrivateKey},
    data_model::{
        NetworkId,
        sumeragi_finality::{KeyedStateRowV1, KeyedStateRowsV1, keyed_state::StateKeyV1},
    },
};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = env::args().collect();
    let root = Path::new(&args[1]);
    let origin = args[2].as_str();
    let height = args[3].parse()?;
    let pair = KeyPair::from_private_key(PrivateKey::from_bytes(Algorithm::Ed25519, &[90; 32])?)?;
    let network =
        NetworkId::from_genesis_hash(HashOf::from_untyped_unchecked(Hash::prehashed([1; 32])));
    let settings = toml::toml! {
        chain = "makoto-state-rows-fixture"
        network_id = (network.to_string())
        torii_url = origin
        [account]
        chain_discriminant = 753
        public_key = (pair.public_key().to_string())
        private_key = (ExposedPrivateKey(pair.private_key().clone()).to_string())
    };
    let client = Client::builder(Config::load_table("state-row-test.toml", settings)?)
        .build()?
        .account_client()?;
    let positions = if args.get(4).is_some_and(|mode| mode == "batch") {
        let ends = fs::read(root.join("ends"))?;
        let packed = fs::read(root.join("packed"))?;
        assert_eq!(ends.len(), 1 + 4 * usize::from(ends[0]));
        let mut start = 0;
        let mut positions = Vec::new();
        for pair in ends[1..].chunks_exact(4) {
            let mid = usize::from(u16::from_le_bytes([pair[0], pair[1]]));
            let end = usize::from(u16::from_le_bytes([pair[2], pair[3]]));
            positions.push(StateKeyV1 {
                table: std::str::from_utf8(&packed[start..mid])?.to_owned(),
                key: packed[mid..end].to_vec(),
            });
            start = end;
        }
        assert_eq!(start, packed.len());
        positions
    } else {
        vec![StateKeyV1 {
            table: fs::read_to_string(root.join("table"))?,
            key: fs::read(root.join("key"))?,
        }]
    };
    // This suite tests dispatch and byte equality, while the verifier suite checks the Merkle witness.
    let response = KeyedStateRowsV1 {
        height,
        block_hash: HashOf::from_untyped_unchecked(Hash::new(b"transport comparison")),
        schema_hash: [1; 32],
        rows: positions
            .iter()
            .map(|position| KeyedStateRowV1 {
                position: position.clone(),
                value: None,
                witness: norito::json::from_str(r#"{"terminal":null,"steps":[]}"#).unwrap(),
            })
            .collect(),
    };
    let bytes = norito::encode_canonical(&response)?;
    fs::write(root.join("response"), &bytes)?;
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let returned = rt.block_on(client.state_rows(height, &positions))?;
    assert_eq!(norito::encode_canonical(&returned)?, bytes);
    Ok(())
}
