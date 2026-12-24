use argon2::{Algorithm, Argon2, Params, PasswordHash, PasswordHasher, PasswordVerifier, Version};
use password_hash::SaltString;
use std::io::{self, Read, Write};

const PROFILE: &str = "$argon2id$v=19$m=19456,t=2,p=1$";

fn passwords() -> [Vec<u8>; 4] {
    [
        b"synthetic password".to_vec(),
        b"fixture-\xc3\xa9\0\xe2\x98\x83".to_vec(),
        Vec::new(),
        vec![b'x'; 1024],
    ]
}

fn main() -> Result<(), &'static str> {
    let algorithm = Argon2::new(Algorithm::Argon2id, Version::V0x13, Params::default());
    let mut args = std::env::args();
    let _ = args.next();
    let op = args.next().ok_or("missing fixture mode")?;
    if args.next().is_some() {
        return Err("invalid fixture mode");
    }
    let pw = passwords();
    if op == "emit" {
        let mut out = io::stdout().lock();
        for (i, password) in pw.iter().enumerate() {
            let raw = [i as u8 + 1; 16];
            let salt = SaltString::encode_b64(&raw).map_err(|_| "fixture salt")?;
            let hash = algorithm.hash_password(password, &salt).map_err(|_| "fixture hash")?.to_string();
            if hash.len() != 97 || !hash.starts_with(PROFILE) {
                return Err("reference profile mismatch");
            }
            writeln!(out, "{}", hash).map_err(|_| "fixture output")?;
        }
    } else if op == "verify" {
        let mut input = String::new();
        io::stdin().take(393).read_to_string(&mut input).map_err(|_| "fixture input")?;
        if input.len() != 392 || !input.ends_with('\n') {
            return Err("fixture framing mismatch");
        }
        let mut rows = input.lines();
        for (i, password) in pw.iter().enumerate() {
            let hash = rows.next().ok_or("fixture row missing")?;
            if hash.len() != 97 || !hash.starts_with(PROFILE) {
                return Err("fixture profile mismatch");
            }
            let parsed = PasswordHash::new(hash).map_err(|_| "fixture PHC parse")?;
            let fixed_salt = SaltString::encode_b64(&[i as u8 + 1; 16]).map_err(|_| "fixture salt")?;
            if parsed.salt.ok_or("fixture salt missing")?.as_str() == fixed_salt.as_str() {
                return Err("fixture unexpectedly used deterministic salt");
            }
            if algorithm.verify_password(password, &parsed).is_err()
                || algorithm.verify_password(b"not this password", &parsed).is_ok() {
                return Err("fixture verification mismatch");
            }
        }
        if rows.next().is_some() {
            return Err("extra fixture row");
        }
    } else {
        return Err("invalid fixture mode");
    }
    Ok(())
}
