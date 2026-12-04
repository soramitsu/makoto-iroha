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
    let position = StateKeyV1 {
        table: fs::read_to_string(root.join("table"))?,
        key: fs::read(root.join("key"))?,
    };
    // This suite tests dispatch and byte equality, while the verifier suite checks the Merkle witness.
    let response = KeyedStateRowsV1 {
        height,
        block_hash: HashOf::from_untyped_unchecked(Hash::new(b"transport comparison")),
        schema_hash: [1; 32],
        rows: vec![KeyedStateRowV1 {
            position: position.clone(),
            value: None,
            witness: norito::json::from_str(r#"{"terminal":null,"steps":[]}"#)?,
        }],
    };
    let bytes = norito::encode_canonical(&response)?;
    fs::write(root.join("response"), &bytes)?;
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let returned = rt.block_on(client.state_rows(height, &[position]))?;
    assert_eq!(norito::encode_canonical(&returned)?, bytes);
    Ok(())
}
