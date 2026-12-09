//! Requesting URLs, following redirects, and classifying what went wrong.

use std::collections::HashMap;
use std::error::Error as StdError;
use std::net::IpAddr;
use std::sync::{Arc, LazyLock, Mutex, Weak};
use std::time::Duration;

use futures_util::stream::{self, StreamExt};
use reqwest::cookie::{CookieStore, Jar};
use reqwest::dns::Resolve;
use reqwest::header::{HeaderMap, COOKIE, LOCATION, SET_COOKIE};
use reqwest::{redirect, Client, Method, StatusCode, Url};
use serde::Deserialize;
use tokio::runtime::Runtime;
use tokio::sync::{OnceCell, Semaphore};
use wreq_util::Profile;

use crate::dns::{self, AnsweredBy, BrowserDns, ChosenDns, LookupError, SystemDns};
use crate::target;

type BoxError = Box<dyn StdError + Send + Sync>;

/// How long an unused connection is kept. Short on purpose: a column of
/// distinct hosts would otherwise hold a socket open per host it has already
/// finished with, and run out of file descriptors.
const IDLE_CONNECTION_LIFETIME: Duration = Duration::from_millis(500);

/// The browser that `retry_as_browser` imitates. Sites grow suspicious of old
/// versions, so move this along when wreq-util adds new ones.
const IMITATED_BROWSER: Profile = Profile::Chrome149;

/// Keyword arguments, pickled across by Polars. Validated on the Python side.
#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Options {
    pub method: String,
    pub default_scheme: Option<String>,
    pub timeout: f64,
    pub connect_timeout: f64,
    pub max_redirects: u32,
    pub max_concurrent_requests: usize,
    pub max_requests_per_host: usize,
    pub user_agent: String,
    /// Each written as `address:port` or `https://address/path`. `None` uses the system resolver.
    pub dns_servers: Option<Vec<String>>,
    /// Always accompanied by `dns_servers`.
    pub public_only: bool,
    pub retry_as_browser: bool,
}

/// What checking one URL found.
///
/// `error` is `None` exactly when the URL resolves.
#[derive(Clone, Debug, Default)]
pub struct Outcome {
    pub valid: bool,
    pub status: Option<u32>,
    pub redirected: Option<bool>,
    pub redirect_count: Option<u32>,
    pub final_url: Option<String>,
    /// The DNS server that answered for the host in `final_url`.
    pub dns_server: Option<String>,
    /// Whether this is what the site told an imitated browser.
    pub used_browser: Option<bool>,
    pub error: Option<&'static str>,
}

impl Outcome {
    /// Whether the URL led to a working page, or `None` if the check could not
    /// tell.
    pub fn resolves(&self) -> Option<bool> {
        match self.error {
            None => Some(true),
            // Some sites leave automated requests hanging instead of refusing
            // them, so silence says no more than a refusal does.
            Some("blocked" | "timeout" | "dns_server_unreachable" | "too_many_open_files") => None,
            Some(_) => Some(false),
        }
    }

    /// Whether the site may have turned us away for not being a browser.
    ///
    /// Not after a 429, which asks for fewer requests.
    fn may_differ_for_browser(&self) -> bool {
        let rate_limited = self.status == Some(u32::from(StatusCode::TOO_MANY_REQUESTS.as_u16()));
        matches!(self.error, Some("blocked" | "timeout")) && !rate_limited
    }

    /// The outcome for text that is not an `http(s)` URL.
    fn invalid() -> Self {
        Self { error: Some("invalid_url"), ..Self::default() }
    }
}

// =============================================================================
// Replies: what either client reports about one request
// =============================================================================

/// The parts of a response that matter here.
struct Reply {
    status: StatusCode,
    headers: HeaderMap,
}

/// Why a request got no response.
struct RequestFailure {
    /// One of the documented `error` values.
    error: &'static str,
    /// Whether the connection was never made.
    never_connected: bool,
}

impl From<reqwest::Error> for RequestFailure {
    /// Classify a failure of the main client.
    fn from(error: reqwest::Error) -> Self {
        Self { error: classify_error(&error), never_connected: error.is_connect() }
    }
}

impl From<wreq::Error> for RequestFailure {
    /// Classify a failure of the browser client, roughly: `check_url` reports
    /// the main client's failure instead.
    fn from(error: wreq::Error) -> Self {
        Self { error: "protocol", never_connected: error.is_connect() }
    }
}

// =============================================================================
// Sessions: what concurrent calls share
// =============================================================================

/// The clients, their rate limits, and the checks currently in flight.
///
/// Polars may split one column across threads and call the plugin once per
/// piece. The pieces share a session, so `max_concurrent_requests` and
/// `max_requests_per_host` bound the whole query, and a URL being checked by
/// one piece is not requested again by another.
struct Session {
    options: Options,
    client: Client,
    /// Present if `retry_as_browser` is set.
    browser: Option<wreq::Client>,
    answered_by: AnsweredBy,
    request_slots: Semaphore,
    host_limits: Mutex<HashMap<String, Arc<Semaphore>>>,
    in_flight: Mutex<HashMap<Url, Weak<OnceCell<Outcome>>>>,
}

/// Live sessions. Held weakly, so a session and everything it remembers are
/// gone once the last call using it returns: results are never cached.
static SESSIONS: Mutex<Vec<Weak<Session>>> = Mutex::new(Vec::new());

static RUNTIME: LazyLock<std::io::Result<Runtime>> = LazyLock::new(|| {
    tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .thread_name("polars-urlcheck")
        .enable_all()
        .build()
});

impl Session {
    /// The live session for these options, or a new one.
    fn get(options: &Options) -> Result<Arc<Self>, BoxError> {
        let mut sessions = SESSIONS.lock().unwrap();
        sessions.retain(|session| session.strong_count() > 0);
        let live = sessions.iter().filter_map(Weak::upgrade).find(|s| s.options == *options);
        if let Some(session) = live {
            return Ok(session);
        }
        let session = Arc::new(Self::new(options.clone())?);
        sessions.push(Arc::downgrade(&session));
        Ok(session)
    }

    /// Build the HTTP clients and the limits the options ask for.
    fn new(options: Options) -> Result<Self, BoxError> {
        // Deprecated for lacking post-quantum key exchange, which does not
        // matter here. Cargo.toml says why not aws-lc-rs. Installing fails
        // only if a provider is already installed, which is fine.
        #[allow(deprecated)]
        let _ = rustls::crypto::ring::default_provider().install_default();
        let connect_timeout = Duration::try_from_secs_f64(options.connect_timeout)?;
        let timeout = Duration::try_from_secs_f64(options.timeout)?;
        let answered_by = AnsweredBy::default();
        let resolver: Arc<dyn Resolve> = match &options.dns_servers {
            None => Arc::new(SystemDns::new(answered_by.clone())),
            Some(servers) => Arc::new(ChosenDns::new(
                servers,
                options.public_only,
                connect_timeout,
                answered_by.clone(),
            )?),
        };
        // A proxy would do its own lookups, with its own DNS.
        let allow_proxy = options.dns_servers.is_none();

        let mut builder = Client::builder()
            .user_agent(&options.user_agent)
            .timeout(timeout)
            .connect_timeout(connect_timeout)
            .pool_idle_timeout(IDLE_CONNECTION_LIFETIME)
            // Followed by hand in `follow_redirects`, which needs the whole chain.
            .redirect(redirect::Policy::none())
            .dns_resolver(resolver.clone());
        if !allow_proxy {
            builder = builder.no_proxy();
        }
        let client = builder.build()?;

        let browser = if options.retry_as_browser {
            let mut builder = wreq::Client::builder()
                .emulation(IMITATED_BROWSER)
                .timeout(timeout)
                .connect_timeout(connect_timeout)
                .pool_idle_timeout(IDLE_CONNECTION_LIFETIME)
                .redirect(wreq::redirect::Policy::none())
                .dns_resolver(BrowserDns(resolver));
            if !allow_proxy {
                builder = builder.no_proxy();
            }
            Some(builder.build()?)
        } else {
            None
        };

        Ok(Self {
            request_slots: Semaphore::new(
                options.max_concurrent_requests.min(Semaphore::MAX_PERMITS),
            ),
            client,
            browser,
            answered_by,
            options,
            host_limits: Mutex::default(),
            in_flight: Mutex::default(),
        })
    }

    /// The limit on simultaneous requests to this URL's host.
    fn host_limit(&self, url: &Url) -> Arc<Semaphore> {
        let permits = self.options.max_requests_per_host.min(Semaphore::MAX_PERMITS);
        let mut host_limits = self.host_limits.lock().unwrap();
        host_limits
            .entry(host_key(url))
            .or_insert_with(|| Arc::new(Semaphore::new(permits)))
            .clone()
    }

    /// The cell for a URL, joining a check another call already has running.
    fn shared_outcome(&self, url: &Url) -> Arc<OnceCell<Outcome>> {
        let mut in_flight = self.in_flight.lock().unwrap();
        if let Some(cell) = in_flight.get(url).and_then(Weak::upgrade) {
            return cell;
        }
        let cell = Arc::new(OnceCell::new());
        in_flight.insert(url.clone(), Arc::downgrade(&cell));
        cell
    }

    /// Check a URL, asking again as a browser if that was requested and might
    /// help.
    ///
    /// The second attempt only counts if the site gave it a real answer.
    /// Otherwise the first says more about what is wrong.
    async fn check_url(&self, url: &Url) -> Outcome {
        let outcome = self.follow_redirects(url, None).await;
        let Some(browser) = &self.browser else { return outcome };
        if !outcome.may_differ_for_browser() {
            return outcome;
        }
        let browser_outcome = self.follow_redirects(url, Some(browser)).await;
        match browser_outcome.error {
            None | Some("http_error") => browser_outcome,
            Some(_) => outcome,
        }
    }

    /// Follow a URL to the end of its redirect chain, as a browser if given one.
    async fn follow_redirects(&self, start: &Url, browser: Option<&wreq::Client>) -> Outcome {
        let mut url = start.clone();
        let mut redirect_count = 0;
        // Scoped to this one chain. Without it, sites that set a cookie and
        // redirect back to themselves look like infinite loops.
        let cookie_jar = Jar::default();
        let (status, error) = loop {
            // Addresses written into a URL never reach the DNS resolver, which
            // is what checks the rest.
            if self.options.public_only && has_private_address(&url) {
                break (None, Some("private_address"));
            }
            let reply = match self.request_url(&url, &cookie_jar, browser).await {
                Ok(reply) => reply,
                Err(failure) => break (None, Some(failure.error)),
            };
            let status = reply.status;
            cookie_jar.set_cookies(&mut reply.headers.get_all(SET_COOKIE).iter(), &url);
            if !is_redirect(status) {
                break (Some(status), status_error(status));
            }
            let Some(next) = redirect_target(&reply.headers, &url) else {
                break (Some(status), Some("bad_redirect"));
            };
            url = next;
            redirect_count += 1;
            if redirect_count > self.options.max_redirects {
                break (Some(status), Some("too_many_redirects"));
            }
        };
        let host = url.host_str().unwrap_or_default();
        let dns_server = self.answered_by.lock().unwrap().get(host).cloned();
        Outcome {
            valid: true,
            status: status.map(|s| u32::from(s.as_u16())),
            redirected: Some(url != *start),
            redirect_count: Some(redirect_count),
            final_url: Some(url.into()),
            dns_server,
            used_browser: Some(browser.is_some()),
            error,
        }
    }

    /// Request one URL, without following redirects.
    ///
    /// `auto` believes a HEAD that succeeds, and asks again with GET when it
    /// does not: plenty of servers reject, mishandle or ignore HEAD for pages
    /// they serve perfectly well. Browsers open pages with GET, so imitating
    /// one starts there.
    async fn request_url(
        &self,
        url: &Url,
        cookie_jar: &Jar,
        browser: Option<&wreq::Client>,
    ) -> Result<Reply, RequestFailure> {
        match self.options.method.as_str() {
            "head" => self.send_request(Method::HEAD, url, cookie_jar, browser).await,
            "auto" if browser.is_none() => {
                let head = self.send_request(Method::HEAD, url, cookie_jar, browser).await;
                let retry = match &head {
                    Ok(reply) => {
                        is_failure(reply.status) && reply.status != StatusCode::TOO_MANY_REQUESTS
                    },
                    // The method was not the problem.
                    Err(failure) => !failure.never_connected,
                };
                if retry {
                    self.send_request(Method::GET, url, cookie_jar, browser).await
                } else {
                    head
                }
            },
            _ => self.send_request(Method::GET, url, cookie_jar, browser).await,
        }
    }

    /// Send one request, once both limits have room for it.
    async fn send_request(
        &self,
        method: Method,
        url: &Url,
        cookie_jar: &Jar,
        browser: Option<&wreq::Client>,
    ) -> Result<Reply, RequestFailure> {
        // Host first: a request queued behind a slow host must not occupy one
        // of the slots the other hosts could be using. The semaphores are
        // never closed, so acquiring cannot fail.
        let host_limit = self.host_limit(url);
        let _host_permit = host_limit.acquire().await.unwrap();
        let _request_permit = self.request_slots.acquire().await.unwrap();
        let mut headers = HeaderMap::new();
        if let Some(cookies) = cookie_jar.cookies(url) {
            headers.insert(COOKIE, cookies);
        }
        // Both resolve once the headers are in. The body is never read.
        if let Some(browser) = browser {
            let response = browser.request(method, url.as_str()).headers(headers).send().await?;
            Ok(Reply { status: response.status(), headers: response.headers().clone() })
        } else {
            let request = self.client.request(method, url.clone()).headers(headers);
            let response = request.send().await?;
            Ok(Reply { status: response.status(), headers: response.headers().clone() })
        }
    }
}

/// The host and port, which is what `max_requests_per_host` applies to.
fn host_key(url: &Url) -> String {
    format!("{}:{}", url.host_str().unwrap_or_default(), url.port_or_known_default().unwrap_or(0))
}

/// Whether a status reports a client or server error.
fn is_failure(status: StatusCode) -> bool {
    status.as_u16() >= 400
}

/// The `error` value for the status at the end of a chain.
///
/// Some statuses mean the server will not say whether the page works, at least
/// not to us. 999 is LinkedIn's.
fn status_error(status: StatusCode) -> Option<&'static str> {
    match status.as_u16() {
        401 | 403 | 429 | 451 | 999 => Some("blocked"),
        400.. => Some("http_error"),
        _ => None,
    }
}

/// Whether the URL's host is an IP address the public cannot reach.
fn has_private_address(url: &Url) -> bool {
    let host = url.host_str().unwrap_or_default().trim_matches(['[', ']']);
    host.parse::<IpAddr>().is_ok_and(|address| !dns::is_public_address(address))
}

/// Whether a status asks the client to go to another URL.
fn is_redirect(status: StatusCode) -> bool {
    matches!(status.as_u16(), 301 | 302 | 303 | 307 | 308)
}

/// Where a redirect points, or `None` if that is nowhere we can follow.
fn redirect_target(headers: &HeaderMap, from: &Url) -> Option<Url> {
    let location = String::from_utf8_lossy(headers.get(LOCATION)?.as_bytes());
    let mut next = from.join(&location).ok()?;
    // RFC 9110 10.2.2: the fragment carries over unless the target has one.
    if next.fragment().is_none() {
        next.set_fragment(from.fragment());
    }
    target::is_http_url(&next).then_some(next)
}

// =============================================================================
// Errors
// =============================================================================

/// Reduce a failed request to one of the documented `error` values.
fn classify_error(error: &reqwest::Error) -> &'static str {
    let mut source: Option<&(dyn StdError + 'static)> = Some(error);
    while let Some(current) = source {
        if let Some(lookup_error) = current.downcast_ref::<LookupError>() {
            return match lookup_error {
                LookupError::NotFound => "dns",
                LookupError::ServerUnreachable => "dns_server_unreachable",
                LookupError::PrivateAddress => "private_address",
            };
        }
        if current.is::<rustls::Error>() {
            return "tls";
        }
        let io = current.downcast_ref::<std::io::Error>();
        // ENFILE and EMFILE: this machine's problem, not the URL's.
        if cfg!(unix) && matches!(io.and_then(|e| e.raw_os_error()), Some(23 | 24)) {
            return "too_many_open_files";
        }
        // `io::Error::source` skips over the error it wraps, which is where
        // the TLS errors are.
        source = match io.and_then(|e| e.get_ref()) {
            Some(inner) => Some(inner),
            None => current.source(),
        };
    }
    if error.is_timeout() {
        "timeout"
    } else if error.is_connect() {
        "connect"
    } else {
        "protocol"
    }
}

// =============================================================================
// Entry point
// =============================================================================

/// Check every value, requesting each distinct URL once.
///
/// Blocks the calling thread. Results line up with the input, and a null
/// input gives `None`.
pub fn check_urls<'a>(
    values: impl Iterator<Item = Option<&'a str>>,
    options: &Options,
) -> Result<Vec<Option<Outcome>>, BoxError> {
    // `row_url_indices[row]` indexes `urls`. The inner `None` is a value that is not
    // a URL, and the outer one is a null.
    let mut urls: Vec<Url> = Vec::new();
    let mut url_positions: HashMap<Url, usize> = HashMap::new();
    let row_url_indices: Vec<Option<Option<usize>>> = values
        .map(|value| {
            value.map(|raw| {
                let url = target::parse_url(raw, options.default_scheme.as_deref())?;
                Some(*url_positions.entry(url).or_insert_with_key(|url| {
                    urls.push(url.clone());
                    urls.len() - 1
                }))
            })
        })
        .collect();

    let mut outcomes = vec![None; urls.len()];
    // Skipped when there is nothing to request, so an empty or all-invalid
    // column never builds a client.
    if !urls.is_empty() {
        let session = &Session::get(options)?;
        let runtime = RUNTIME.as_ref()?;
        // More checks than request slots, so that ones waiting on a busy host
        // do not leave slots idle.
        let max_concurrent_checks =
            options.max_concurrent_requests.saturating_mul(4).min(urls.len());
        runtime.block_on(async {
            let mut checks = stream::iter(interleave_hosts(&urls))
                .map(|i| {
                    let url = &urls[i];
                    async move {
                        let cell = session.shared_outcome(url);
                        (i, cell.get_or_init(|| session.check_url(url)).await.clone())
                    }
                })
                .buffer_unordered(max_concurrent_checks);
            while let Some((i, outcome)) = checks.next().await {
                outcomes[i] = Some(outcome);
            }
        });
    }

    Ok(row_url_indices
        .into_iter()
        .map(|url_index| {
            url_index.map(|index| {
                index.and_then(|i| outcomes[i].clone()).unwrap_or_else(Outcome::invalid)
            })
        })
        .collect())
}

/// Indices into `urls`, reordered to take one URL from each host in turn.
///
/// A column sorted by URL would otherwise fill the window with a single host
/// and crawl along at `max_requests_per_host` while every other host waits.
fn interleave_hosts(urls: &[Url]) -> Vec<usize> {
    let mut counts: HashMap<String, usize> = HashMap::new();
    let mut ranked: Vec<(usize, usize)> = urls
        .iter()
        .enumerate()
        .map(|(i, url)| {
            let count = counts.entry(host_key(url)).or_default();
            *count += 1;
            (*count, i)
        })
        .collect();
    ranked.sort_unstable();
    ranked.into_iter().map(|(_, i)| i).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// One busy host does not push the others to the back.
    #[test]
    fn hosts_take_turns() {
        let urls: Vec<Url> = ["http://a/1", "http://a/2", "http://a/3", "http://b/1", "http://c/1"]
            .iter()
            .map(|u| Url::parse(u).unwrap())
            .collect();
        assert_eq!(interleave_hosts(&urls), [0, 3, 4, 1, 2]);
    }
}
