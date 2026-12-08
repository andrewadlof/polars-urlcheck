//! Deciding what a cell's text refers to, without touching the network.

use reqwest::Url;

/// Parse a cell into an `http(s)` URL, or `None` if it is not one.
///
/// Text with no `scheme://` is accepted only when `default_scheme` is given
/// and it looks like a hostname. Values such as `N/A`, `jane@example.com` and
/// `mailto:jane@example.com` are common in URL columns, and the second
/// condition stops them from being requested as `https://{text}`.
pub fn parse_url(raw: &str, default_scheme: Option<&str>) -> Option<Url> {
    let raw = raw.trim();
    let url = if has_scheme(raw) {
        Url::parse(raw).ok()?
    } else {
        let rest = raw.strip_prefix("//").unwrap_or(raw);
        if !looks_like_host(rest) {
            return None;
        }
        Url::parse(&format!("{}://{rest}", default_scheme?)).ok()?
    };
    (is_http_url(&url) && url.host_str().is_some_and(|host| !host.is_empty())).then_some(url)
}

/// Whether a parsed URL uses `http` or `https`.
pub fn is_http_url(url: &Url) -> bool {
    matches!(url.scheme(), "http" | "https")
}

/// Whether the text starts with `scheme://`. A `://` further along, as in
/// `example.com/?next=https://other.com`, does not count.
fn has_scheme(raw: &str) -> bool {
    raw.split_once("://").is_some_and(|(scheme, _)| !scheme.contains(['/', '?', '#']))
}

/// Whether scheme-less text begins with `host.tld` or `localhost`, with an
/// optional port.
fn looks_like_host(rest: &str) -> bool {
    let authority = rest.split(['/', '?', '#']).next().unwrap_or_default();
    let (host, port) = authority.split_once(':').unwrap_or((authority, "0"));
    let dotted = host.trim_end_matches('.').contains('.') && !host.starts_with('.');
    (dotted || host.eq_ignore_ascii_case("localhost"))
        && !host.contains('@')
        && !port.is_empty()
        && port.bytes().all(|b| b.is_ascii_digit())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Parse with `https` as the default scheme.
    fn https(raw: &str) -> Option<String> {
        parse_url(raw, Some("https")).map(String::from)
    }

    /// Accepted values parse to the expected normalized URL.
    #[test]
    fn accepts_urls_and_bare_hosts() {
        for (raw, want) in [
            ("https://example.com", "https://example.com/"),
            ("  HTTP://Example.COM/A ", "http://example.com/A"),
            ("example.com", "https://example.com/"),
            ("//example.com/x", "https://example.com/x"),
            ("example.com:8080/x", "https://example.com:8080/x"),
            ("localhost:3000", "https://localhost:3000/"),
            ("example.com/?next=http://b.com", "https://example.com/?next=http://b.com"),
            ("http://[::1]:80/", "http://[::1]/"),
            ("bücher.de", "https://xn--bcher-kva.de/"),
        ] {
            assert_eq!(https(raw).as_deref(), Some(want), "{raw:?}");
        }
    }

    /// Placeholders, emails, other schemes and malformed URLs are rejected.
    #[test]
    fn rejects_everything_else() {
        for raw in [
            "",
            "   ",
            "N/A",
            "none",
            "not a url",
            "...",
            "https://",
            "https://exa mple.com",
            "https://example.com:99999",
            "ftp://example.com",
            "mailto:jane@example.com",
            "jane@example.com",
            "javascript:void(0)",
            "/relative/path.html",
            "example.com:",
        ] {
            assert_eq!(https(raw), None, "{raw:?}");
        }
    }

    /// Without a default scheme, only full URLs are accepted.
    #[test]
    fn bare_hosts_need_a_default_scheme() {
        assert!(parse_url("example.com", None).is_none());
        assert!(parse_url("https://example.com", None).is_some());
    }
}
