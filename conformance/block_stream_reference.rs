//! Stock oracle for canonical Torii block subscription requests.
use iroha::data_model::block::stream::BlockSubscriptionRequest;
use std::io::{self, Write};
use std::num::NonZeroU64;
fn main() {
    let n = std::env::args().nth(1).unwrap().parse().unwrap();
    let sub = BlockSubscriptionRequest::new(NonZeroU64::new(n).unwrap());
    let v = norito::encode_canonical(&sub).unwrap();
    io::stdout().write_all(&v).unwrap();
}
