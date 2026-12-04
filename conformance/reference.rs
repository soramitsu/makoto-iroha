//! Compare a bounded Norito HTTP response with the Rust Iroha public reader.
use std::{
    env,
    io::{self, Write},
    process::ExitCode,
    time::{Duration, Instant},
};

use iroha::http::PublicHttpClient;

fn main() -> ExitCode {
    let target = env::args().nth(1).unwrap().parse().unwrap();
    let read = PublicHttpClient::new().get_bytes_blocking(
        &target,
        Instant::now() + Duration::from_secs(10),
        1024,
    );
    match read {
        Ok(bytes) => {
            io::stdout().write_all(&bytes).unwrap();
            ExitCode::SUCCESS
        }
        Err(_) => ExitCode::from(1),
    }
}
