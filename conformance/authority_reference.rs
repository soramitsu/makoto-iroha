//! Emit grants and role queries from Rust's default typed query builder.
use iroha::{
    crypto::{Algorithm, Hash, HashOf, KeyPair, PrivateKey},
    data_model::{
        NetworkId,
        permission::Permission,
        prelude::{AccountId, Registrable, Role, RoleId},
        query::{
            QueryOutput, QueryOutputBatchBox as B, QueryOutputBatchBoxTuple as T, QueryRequest,
            QueryResponse, builder::QueryBuilder, permission::FindPermissionsByAccountId,
            role::FindRoles,
        },
    },
};
use iroha_version::codec::EncodeVersioned;
use std::{env, fs, num::NonZeroU64, path::PathBuf};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let dir = PathBuf::from(env::args().nth(1).unwrap());
    let i: u8 = env::args().nth(2).unwrap().parse()?;
    let pair =
        KeyPair::from_private_key(PrivateKey::from_bytes(Algorithm::Ed25519, &[i + 1; 32])?)?;
    let selected =
        KeyPair::from_private_key(PrivateKey::from_bytes(Algorithm::Ed25519, &[i ^ 0xff; 32])?)?;
    let who = AccountId::new(selected.public_key().clone());
    let who_key = selected.public_key().to_bytes().1;
    fs::write(dir.join("key"), who_key)?;
    let account = AccountId::new(pair.public_key().clone());
    let network =
        NetworkId::from_genesis_hash(HashOf::from_untyped_unchecked(Hash::prehashed([i | 1; 32])));
    let direct = QueryBuilder::new(&(), FindPermissionsByAccountId::new(who.clone()))
        .into_request()
        .1;
    let roles = QueryBuilder::new(&(), FindRoles).into_request().1;
    let perm = Permission::new("Example".parse()?, "testing");
    let id: RoleId = "sample".parse()?;
    let mut role = Role::new(id, who)
        .add_permission(perm.clone())
        .build(&account);
    role.ensure_permission_epochs(31);
    let perm_vec = vec![perm];
    let role_vec = vec![role];
    for (prefix, q, batch, bare) in [
        (
            "direct",
            direct,
            B::Permission(perm_vec.clone()),
            norito::codec::encode_adaptive(&perm_vec),
        ),
        (
            "roles",
            roles,
            B::Role(role_vec.clone()),
            norito::codec::encode_adaptive(&role_vec),
        ),
    ] {
        let p = QueryRequest::Start(q);
        fs::write(
            dir.join(format!("{prefix}.request")),
            norito::codec::encode_adaptive(&p),
        )?;
        let sig = p
            .with_authority(
                network.clone(),
                account.clone(),
                u64::MAX - u64::from(i),
                NonZeroU64::new(u64::from(i) + 1).unwrap(),
                [i + 1; 32],
            )
            .try_sign(&pair)?;
        fs::write(dir.join(format!("{prefix}.signed")), sig.encode_versioned())?;
        let tuple = T::new(vec![batch])?;
        for (suffix, response) in [
            ("response", QueryOutput::new(tuple.clone(), 0, None)),
            (
                "unknown",
                QueryOutput::new_bounded(tuple.clone(), false, None),
            ),
            ("more", QueryOutput::new(tuple, 1, None)),
        ] {
            fs::write(
                dir.join(format!("{prefix}.{suffix}")),
                norito::to_bytes(&QueryResponse::Iterable(response))?,
            )?;
        }
        fs::write(dir.join(format!("{prefix}.original")), bare)?;
    }
    Ok(())
}
