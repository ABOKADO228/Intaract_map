//! Shared server password. Credentials are checked before any API handler executes.
use base64::{Engine, engine::general_purpose::STANDARD};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

pub fn server_password(
    primary: Option<String>,
    legacy_token: Option<String>,
) -> Result<String, &'static str> {
    let value = primary
        .or(legacy_token)
        .ok_or("Set MAP_SERVER_PASSWORD before starting the server")?;
    let password = value.trim();
    if password.is_empty() || password.len() > 4096 || password.chars().any(char::is_control) {
        return Err(
            "MAP_SERVER_PASSWORD must be non-empty, at most 4096 UTF-8 bytes and contain no control characters",
        );
    }
    Ok(password.into())
}

pub(crate) fn matches_password(password: &str, authorization: Option<&str>) -> bool {
    if password.trim().is_empty() {
        return false;
    }
    let supplied = authorization.and_then(|header| {
        if let Some(value) = header.strip_prefix("Basic ") {
            let bytes = STANDARD.decode(value).ok()?;
            let credentials = String::from_utf8(bytes).ok()?;
            credentials.strip_prefix("map:").map(str::to_owned)
        } else {
            // Existing integrations using MAP_API_TOKEN/Bearer remain compatible.
            header.strip_prefix("Bearer ").map(str::to_owned)
        }
    });
    let Some(supplied) = supplied else {
        return false;
    };
    Sha256::digest(password.as_bytes())
        .ct_eq(&Sha256::digest(supplied.as_bytes()))
        .into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn password_is_required_for_local_and_external_startup() {
        assert!(server_password(None, None).is_err());
        assert!(server_password(Some("  ".into()), Some("legacy".into())).is_err());
        assert!(server_password(Some("bad\npassword".into()), None).is_err());
        assert_eq!(
            server_password(Some("новый пароль 🔑".into()), Some("old".into())).unwrap(),
            "новый пароль 🔑"
        );
        assert_eq!(
            server_password(None, Some("legacy".into())).unwrap(),
            "legacy"
        );
    }

    #[test]
    fn checks_unicode_password_and_rejects_malformed_and_wrong_credentials() {
        let password = "пароль: с пробелами 🔑";
        let header = format!("Basic {}", STANDARD.encode(format!("map:{password}")));
        assert!(matches_password(password, Some(&header)));
        for header in [
            None,
            Some("Basic invalid!"),
            Some("Bearer wrong"),
            Some("Basic b3RoZXI6cGFzc3dvcmQ="),
        ] {
            assert!(!matches_password(password, header));
        }
        assert!(matches_password("old-token", Some("Bearer old-token")));
        assert!(!matches_password("", Some("Bearer ")));
    }
}
