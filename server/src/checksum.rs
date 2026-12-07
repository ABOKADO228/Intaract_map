use sha2::{Digest, Sha256};

pub fn digest(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}
