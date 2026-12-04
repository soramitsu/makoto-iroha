//! Write a Rust signed query, its response and the canonical asset-definition preimage.
use std::{env, fs, num::NonZeroU64, path::PathBuf};

use iroha::{
    crypto::{Algorithm, Hash, HashOf, KeyPair, PrivateKey},
    data_model::{
        NetworkId,
        asset::{Asset, AssetBalancePolicy, AssetId},
        parameter::{CustomParameter, Parameters},
        prelude::{AccountId, AssetDefinition, AssetDefinitionId, Registrable},
        query::{
            QueryRequest, QueryResponse, SingularQueryBox, SingularQueryOutputBox,
            asset::prelude::{FindAssetById, FindAssetDefinitionById},
            executor::prelude::FindParameters,
        },
    },
};
use iroha_version::codec::EncodeVersioned;

fn main() {
    let directory = PathBuf::from(env::args().nth(1).unwrap());
    let index: u8 = env::args().nth(2).unwrap().parse().unwrap();
    let seed_byte = index + 1;
    let seed = [seed_byte; 32];
    let sk = PrivateKey::from_bytes(Algorithm::Ed25519, &seed).unwrap();
    let pair = KeyPair::from_private_key(sk).unwrap();
    let authority = AccountId::new(pair.public_key().clone());
    let mut id = [index; 16];
    id[6] = 0x4f;
    id[8] = 0x80;
    let definition = AssetDefinitionId::from_uuid_bytes(id).unwrap();
    let genesis = [index | 1; 32];
    let network =
        NetworkId::from_genesis_hash(HashOf::from_untyped_unchecked(Hash::prehashed(genesis)));
    let created = u64::MAX - u64::from(index);
    let ttl = u64::from(index) + 1;
    let nonce = [index + 1; 32];
    let mut input = Vec::from(seed);
    input.extend_from_slice(&genesis);
    input.extend_from_slice(&id);
    input.extend_from_slice(&created.to_le_bytes());
    input.extend_from_slice(&ttl.to_le_bytes());
    input.extend_from_slice(&nonce);
    let query = QueryRequest::Singular(SingularQueryBox::FindAssetDefinitionById(
        FindAssetDefinitionById::new(definition.clone()),
    ));
    let sign = |query: QueryRequest| {
        query
            .with_authority(
                network.clone(),
                authority.clone(),
                created,
                NonZeroU64::new(ttl).unwrap(),
                nonce,
            )
            .try_sign(&pair)
            .unwrap()
    };
    let holder = KeyPair::from_private_key(
        PrivateKey::from_bytes(Algorithm::Ed25519, &[seed_byte ^ 0xff; 32]).unwrap(),
    )
    .unwrap();
    let holding_id = AssetId::new(
        definition.clone(),
        AccountId::new(holder.public_key().clone()),
    );
    let holding = Asset::new(holding_id.clone(), u32::from(index));
    let holding_query = sign(QueryRequest::Singular(SingularQueryBox::FindAssetById(
        FindAssetById::new(holding_id.clone()),
    )));
    let holding_response = QueryResponse::Singular(SingularQueryOutputBox::Asset(holding));
    let missing =
        iroha_torii_shared::ErrorEnvelope::new("query_asset_not_found", "asset is missing")
            .with_details(iroha_torii_shared::ErrorDetails {
                query_asset_not_found: Some(holding_id.clone()),
                ..Default::default()
            });
    let unrelated =
        iroha_torii_shared::ErrorEnvelope::new("query_validation_failed", "asset is missing")
            .with_details(iroha_torii_shared::ErrorDetails {
                query_asset_not_found: Some(holding_id),
                ..Default::default()
            });
    let signed = sign(query);
    let parameters_query = sign(QueryRequest::Singular(SingularQueryBox::FindParameters(
        FindParameters,
    )));
    let mut parameters = Parameters::default();
    parameters.custom = [CustomParameter::new(
        "fixture".parse().unwrap(),
        "x".repeat(usize::from(index) + 1).as_str(),
    )]
    .into_iter()
    .collect();
    let parameters_bare = norito::codec::encode_adaptive(&parameters);
    let parameters_response =
        QueryResponse::Singular(SingularQueryOutputBox::Parameters(parameters));
    let asset = AssetDefinition::numeric(
        definition,
        "a".repeat(1 + usize::from(index)),
        AssetBalancePolicy::Global,
        None,
    )
    .build(&authority);
    let bare = norito::codec::encode_adaptive(&asset);
    let response = QueryResponse::Singular(SingularQueryOutputBox::AssetDefinition(asset));
    for (name, bytes) in [
        ("holding.signed", holding_query.encode_versioned()),
        ("holding.key", holder.public_key().to_bytes().1.to_vec()),
        (
            "holding.response",
            norito::to_bytes(&holding_response).unwrap(),
        ),
        ("holding.absent", norito::to_bytes(&missing).unwrap()),
        ("holding.unrelated", norito::to_bytes(&unrelated).unwrap()),
        ("parameters.signed", parameters_query.encode_versioned()),
        ("parameters.bare", parameters_bare),
        (
            "parameters.response",
            norito::to_bytes(&parameters_response).unwrap(),
        ),
        ("input", input),
        ("signed", signed.encode_versioned()),
        ("bare", bare),
        ("response", norito::to_bytes(&response).unwrap()),
    ] {
        fs::write(directory.join(name), bytes).unwrap();
    }
}
