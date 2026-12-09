//! Looking up hostnames, through the system or through chosen DNS servers.

use std::collections::{HashMap, HashSet};
use std::error::Error as StdError;
use std::fmt;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use hickory_resolver::config::{
    ConnectionConfig, LookupIpStrategy, NameServerConfig, ResolveHosts, ResolverConfig,
};
use hickory_resolver::net::runtime::TokioRuntimeProvider;
use hickory_resolver::net::{DnsError, NetError};
use hickory_resolver::proto::op::ResponseCode;
use hickory_resolver::TokioResolver;
use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use reqwest::Url;

type BoxError = Box<dyn StdError + Send + Sync>;

/// Which DNS server answered for each host, shared by a resolver and the
/// session using it.
///
/// Hosts are missing if no server answered or if no lookup was made, as when a
/// proxy makes its own.
pub type AnsweredBy = Arc<Mutex<HashMap<String, String>>>;

/// What the system resolver is recorded as. It does not say which of its
/// sources an answer came from.
const SYSTEM_DNS_NAME: &str = "system";

/// Note which DNS server answered for a host.
fn record_answer(answered_by: &AnsweredBy, host: &str, server: &str) {
    answered_by.lock().unwrap().insert(host.to_owned(), server.to_owned());
}

/// Why a hostname gave no usable address.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum LookupError {
    /// The name does not exist, or its own DNS is broken.
    NotFound,
    /// The chosen DNS servers did not answer, so nothing was learned.
    ServerUnreachable,
    /// The name exists, but only leads to private addresses.
    PrivateAddress,
}

impl fmt::Display for LookupError {
    /// Describe the failed lookup.
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::NotFound => "host not found",
            Self::ServerUnreachable => "no answer from the DNS servers",
            Self::PrivateAddress => "host has no public address",
        })
    }
}

impl StdError for LookupError {}

// =============================================================================
// The system resolver
// =============================================================================

/// The system resolver, minus search domains.
///
/// Resolvers retry a name they cannot find under each `search` domain in
/// `/etc/resolv.conf`. Where one of those has a wildcard record, as home and
/// office networks often do, every dead domain "exists" and is some local
/// server. So dotted names are looked up as absolute, with a trailing dot.
///
/// The trailing dot also bypasses `/etc/hosts`, so names listed there are left
/// alone. Windows does not apply search domains to dotted names.
pub struct SystemDns {
    hosts_file_names: HashSet<String>,
    answered_by: AnsweredBy,
}

impl SystemDns {
    /// Read the hosts file, treating a missing one as empty.
    pub fn new(answered_by: AnsweredBy) -> Self {
        let text =
            if cfg!(unix) { std::fs::read("/etc/hosts").unwrap_or_default() } else { Vec::new() };
        Self { hosts_file_names: parse_hosts_file(&String::from_utf8_lossy(&text)), answered_by }
    }

    /// The name to hand to the system resolver for this host.
    fn lookup_name(&self, name: &str) -> String {
        let absolute = cfg!(unix)
            && name.contains('.')
            && !name.ends_with('.')
            && !self.hosts_file_names.contains(&name.to_ascii_lowercase());
        if absolute {
            format!("{name}.")
        } else {
            name.to_owned()
        }
    }
}

/// The names an `/etc/hosts` file defines, lowercased.
fn parse_hosts_file(text: &str) -> HashSet<String> {
    text.lines()
        .filter_map(|line| line.split('#').next())
        .flat_map(|line| line.split_whitespace().skip(1))
        .map(str::to_ascii_lowercase)
        .collect()
}

impl Resolve for SystemDns {
    /// Look up a host's addresses.
    fn resolve(&self, name: Name) -> Resolving {
        let lookup_name = self.lookup_name(name.as_str());
        record_answer(&self.answered_by, name.as_str(), SYSTEM_DNS_NAME);
        Box::pin(async move {
            match tokio::net::lookup_host((lookup_name, 0)).await {
                Ok(addresses) => Ok(Box::new(addresses.collect::<Vec<_>>().into_iter()) as Addrs),
                Err(_) => Err(Box::new(LookupError::NotFound) as BoxError),
            }
        })
    }
}

// =============================================================================
// The browser client's resolver
// =============================================================================

/// Lets the browser client share the main client's resolver, so that both ask
/// the same servers and refuse the same addresses.
pub struct BrowserDns(pub Arc<dyn Resolve>);

impl wreq::dns::Resolve for BrowserDns {
    /// Look up a host's addresses.
    fn resolve(&self, name: wreq::dns::Name) -> wreq::dns::Resolving {
        match name.as_str().parse() {
            Ok(name) => self.0.resolve(name),
            Err(_) => Box::pin(async { Err(Box::new(LookupError::NotFound) as BoxError) }),
        }
    }
}

// =============================================================================
// Chosen DNS servers
// =============================================================================

/// Asks specific DNS servers, ignoring everything the system has configured.
#[derive(Clone)]
pub struct ChosenDns {
    servers: Arc<[ChosenServer]>,
    /// Index of the last server to answer, which is asked first next time. It
    /// saves waiting for a dead server again on every lookup.
    preferred_server: Arc<AtomicUsize>,
    public_only: bool,
    time_limit_per_server: Duration,
    answered_by: AnsweredBy,
}

/// One DNS server, with a resolver that asks only it.
struct ChosenServer {
    name: String,
    resolver: TokioResolver,
}

impl ChosenDns {
    /// Set up `servers`, each written as `address:port` or as
    /// `https://address/path`.
    pub fn new(
        servers: &[String],
        public_only: bool,
        connect_timeout: Duration,
        answered_by: AnsweredBy,
    ) -> Result<Self, BoxError> {
        // Ends before `connect_timeout` does, so that silence from the DNS
        // servers is not mistaken for silence from the website.
        let time_limit_per_server = connect_timeout.mul_f64(0.8) / servers.len().max(1) as u32;
        let servers = servers
            .iter()
            .map(|server| ChosenServer::new(server, time_limit_per_server))
            .collect::<Result<_, _>>()?;
        Ok(Self {
            servers,
            preferred_server: Arc::default(),
            public_only,
            time_limit_per_server,
            answered_by,
        })
    }

    /// Ask each server in turn until one answers, and note which did.
    async fn lookup(&self, host: &str) -> Result<Vec<IpAddr>, LookupError> {
        let lookup_name = format!("{}.", host.trim_end_matches('.'));
        let preferred = self.preferred_server.load(Ordering::Relaxed);
        let mut failure = LookupError::ServerUnreachable;
        for offset in 0..self.servers.len() {
            let index = (preferred + offset) % self.servers.len();
            let server = &self.servers[index];
            let lookup = server.resolver.lookup_ip(lookup_name.as_str());
            let addresses = match tokio::time::timeout(self.time_limit_per_server, lookup).await {
                Ok(Ok(answer)) => answer.iter().collect(),
                Ok(Err(NetError::Dns(DnsError::NoRecordsFound(_)))) => Vec::new(),
                // The server is fine but could not get an answer itself.
                // Another might, so this only counts if none do.
                Ok(Err(NetError::Dns(DnsError::ResponseCode(ResponseCode::ServFail)))) => {
                    record_answer(&self.answered_by, host, &server.name);
                    failure = LookupError::NotFound;
                    continue;
                },
                _ => continue,
            };
            self.preferred_server.store(index, Ordering::Relaxed);
            record_answer(&self.answered_by, host, &server.name);
            return Ok(addresses);
        }
        Err(failure)
    }
}

impl ChosenServer {
    /// Set up a resolver for one server.
    fn new(server: &str, time_limit: Duration) -> Result<Self, BoxError> {
        let name_server = if server.starts_with("https://") {
            https_name_server(&Url::parse(server)?)?
        } else {
            plain_name_server(server.parse()?)
        };
        let config = ResolverConfig::from_name_servers(vec![name_server]);
        let mut builder =
            TokioResolver::builder_with_config(config, TokioRuntimeProvider::default());
        let options = builder.options_mut();
        options.use_hosts_file = ResolveHosts::Never;
        options.ip_strategy = LookupIpStrategy::Ipv4AndIpv6;
        // Leaves time to ask again if a packet is lost.
        options.timeout = time_limit / 2;
        Ok(Self { name: server.to_owned(), resolver: builder.build()? })
    }
}

/// Configure one ordinary DNS server, over UDP with TCP for long answers.
fn plain_name_server(address: SocketAddr) -> NameServerConfig {
    let connections = [ConnectionConfig::udp(), ConnectionConfig::tcp()]
        .into_iter()
        .map(|mut connection| {
            connection.port = address.port();
            connection
        })
        .collect();
    NameServerConfig::new(address.ip(), true, connections)
}

/// Configure one DNS over HTTPS server.
///
/// Networks can and do answer ordinary DNS queries addressed to somebody else.
/// They cannot do that here, because the certificate has to match the address.
fn https_name_server(url: &Url) -> Result<NameServerConfig, BoxError> {
    let host = url.host_str().unwrap_or_default().trim_matches(['[', ']']);
    let mut connection = ConnectionConfig::https(host.into(), Some(url.path().into()));
    connection.port = url.port_or_known_default().unwrap_or(443);
    Ok(NameServerConfig::new(host.parse()?, true, vec![connection]))
}

impl Resolve for ChosenDns {
    /// Look up a host's addresses, keeping only public ones if asked to.
    fn resolve(&self, name: Name) -> Resolving {
        let dns = self.clone();
        Box::pin(async move {
            let mut addresses = dns.lookup(name.as_str()).await?;
            if addresses.is_empty() {
                return Err(LookupError::NotFound.into());
            }
            if dns.public_only {
                addresses.retain(|&address| is_public_address(address));
                if addresses.is_empty() {
                    return Err(LookupError::PrivateAddress.into());
                }
            }
            // IPv4 first, because many machines have no working IPv6 route.
            addresses.sort_by_key(IpAddr::is_ipv6);
            Ok(Box::new(addresses.into_iter().map(|address| SocketAddr::new(address, 0))) as Addrs)
        })
    }
}

/// Whether an address is one the public internet can reach.
pub fn is_public_address(address: IpAddr) -> bool {
    match address {
        IpAddr::V4(address) => is_public_ipv4(address),
        IpAddr::V6(address) => match address.to_ipv4_mapped() {
            Some(mapped) => is_public_ipv4(mapped),
            None => is_public_ipv6(address),
        },
    }
}

/// Whether an IPv4 address is outside the IANA special-purpose ranges.
fn is_public_ipv4(address: Ipv4Addr) -> bool {
    let [first, second, third, _] = address.octets();
    !(address.is_private()
        || address.is_loopback()
        || address.is_link_local()
        || address.is_documentation()
        || first == 0
        // Carrier-grade NAT, which Tailscale also uses.
        || (first == 100 && (64..128).contains(&second))
        || (first == 192 && second == 0 && third == 0)
        // Benchmarking.
        || (first == 198 && (18..20).contains(&second))
        // Multicast, reserved and broadcast.
        || first >= 224)
}

/// Whether an IPv6 address is ordinary global unicast (`2000::/3`), excluding
/// documentation addresses and the ranges that tunnel to an IPv4 address.
fn is_public_ipv6(address: Ipv6Addr) -> bool {
    let [first, second, ..] = address.segments();
    first & 0xe000 == 0x2000
        && first != 0x2002
        && !(first == 0x2001 && (second == 0 || second == 0x0db8))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Only dotted names missing from the hosts file become absolute.
    #[test]
    #[cfg(unix)]
    fn search_domains_are_bypassed_but_the_hosts_file_is_not() {
        let hosts_file_names =
            parse_hosts_file("127.0.0.1 localhost\n# 1.1.1.1 off.test\n::1 A.test b.test # c\n");
        let dns = SystemDns { hosts_file_names, answered_by: AnsweredBy::default() };
        for (name, want) in [
            ("example.com", "example.com."),
            ("example.com.", "example.com."),
            ("off.test", "off.test."),
            ("a.test", "a.test"),
            ("b.test", "b.test"),
            ("localhost", "localhost"),
            ("intranet", "intranet"),
        ] {
            assert_eq!(dns.lookup_name(name), want);
        }
    }

    /// Addresses on either side of each special range are told apart.
    #[test]
    fn public_addresses_are_recognized() {
        for public in [
            "1.1.1.1",
            "100.63.0.1",
            "100.128.0.1",
            "172.32.0.1",
            "198.20.0.1",
            "223.255.255.255",
            "2606:4700::1111",
            "::ffff:1.1.1.1",
        ] {
            assert!(is_public_address(public.parse().unwrap()), "{public}");
        }
        for private in [
            "0.0.0.0",
            "10.0.0.1",
            "100.64.0.1",
            "127.0.0.1",
            "169.254.169.254",
            "172.16.0.1",
            "192.168.1.10",
            "198.18.0.1",
            "224.0.0.1",
            "255.255.255.255",
            "::",
            "::1",
            "fd00::1",
            "fe80::1",
            "2001:db8::1",
            "2002:c0a8:010a::1",
            "::ffff:192.168.1.10",
        ] {
            assert!(!is_public_address(private.parse().unwrap()), "{private}");
        }
    }
}
