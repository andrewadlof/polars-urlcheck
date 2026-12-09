//! Polars expression plugin that checks whether URLs resolve.
//!
//! The compiled cdylib serves two masters:
//!
//! * Polars `dlopen`s it and calls the C-ABI symbols emitted by
//!   `#[polars_expr]`.
//! * Python imports it as `polars_urlcheck._internal` for the scalar helper.
//!
//! Both go through [`check::check_urls`], so there is one implementation.

mod check;
mod dns;
mod target;

use polars::prelude::*;
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use pyo3_polars::derive::polars_expr;
use serde::Deserialize;

use crate::check::{check_urls, Options, Outcome};

/// Keyword arguments for `url_is_valid`.
#[derive(Deserialize)]
struct IsValidOptions {
    default_scheme: Option<String>,
}

/// Whether each value is an `http(s)` URL. Never touches the network.
#[polars_expr(output_type=Boolean)]
fn url_is_valid(inputs: &[Series], kwargs: IsValidOptions) -> PolarsResult<Series> {
    let urls = inputs[0].str()?;
    let scheme = kwargs.default_scheme.as_deref();
    let out: BooleanChunked = urls
        .iter()
        .map(|value| value.map(|raw| target::parse_url(raw, scheme).is_some()))
        .collect();
    Ok(out.with_name(urls.name().clone()).into_series())
}

/// The struct type `url_check` returns.
fn url_check_output(input_fields: &[Field]) -> PolarsResult<Field> {
    let fields = vec![
        Field::new("valid".into(), DataType::Boolean),
        Field::new("resolves".into(), DataType::Boolean),
        Field::new("status".into(), DataType::UInt32),
        Field::new("redirected".into(), DataType::Boolean),
        Field::new("redirect_count".into(), DataType::UInt32),
        Field::new("final_url".into(), DataType::String),
        Field::new("dns_server".into(), DataType::String),
        Field::new("used_browser".into(), DataType::Boolean),
        Field::new("error".into(), DataType::String),
    ];
    Ok(Field::new(input_fields[0].name().clone(), DataType::Struct(fields)))
}

/// Request every URL and report where it ended up, as one struct.
#[polars_expr(output_type_func=url_check_output)]
fn url_check(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    let urls = inputs[0].str()?;
    let rows = check_urls(urls.iter(), &kwargs)
        .map_err(|e| polars_err!(ComputeError: "could not start checking URLs: {e:?}"))?;

    let boolean_field = |name: &str, get: fn(&Outcome) -> Option<bool>| {
        let column: BooleanChunked = rows.iter().map(|row| row.as_ref().and_then(get)).collect();
        column.with_name(name.into()).into_series()
    };
    let integer_field = |name: &str, get: fn(&Outcome) -> Option<u32>| {
        let column: UInt32Chunked = rows.iter().map(|row| row.as_ref().and_then(get)).collect();
        column.with_name(name.into()).into_series()
    };
    let string_field = |name: &str, get: fn(&Outcome) -> Option<&str>| {
        let column: StringChunked = rows.iter().map(|row| row.as_ref().and_then(get)).collect();
        column.with_name(name.into()).into_series()
    };
    let fields = [
        boolean_field("valid", |outcome| Some(outcome.valid)),
        boolean_field("resolves", Outcome::resolves),
        integer_field("status", |outcome| outcome.status),
        boolean_field("redirected", |outcome| outcome.redirected),
        integer_field("redirect_count", |outcome| outcome.redirect_count),
        string_field("final_url", |outcome| outcome.final_url.as_deref()),
        string_field("dns_server", |outcome| outcome.dns_server.as_deref()),
        boolean_field("used_browser", |outcome| outcome.used_browser),
        string_field("error", |outcome| outcome.error),
    ];
    Ok(StructChunked::from_series(urls.name().clone(), urls.len(), fields.iter())?.into_series())
}

/// Scalar counterpart of `url_check`, wrapped by `polars_urlcheck.check_url`.
#[pyfunction]
#[pyo3(signature = (url, *, method, default_scheme, timeout, connect_timeout, max_redirects, max_concurrent_requests, max_requests_per_host, user_agent, dns_servers, public_only, retry_as_browser))]
#[allow(clippy::too_many_arguments)]
fn check_single_url<'py>(
    py: Python<'py>,
    url: &str,
    method: String,
    default_scheme: Option<String>,
    timeout: f64,
    connect_timeout: f64,
    max_redirects: u32,
    max_concurrent_requests: usize,
    max_requests_per_host: usize,
    user_agent: String,
    dns_servers: Option<Vec<String>>,
    public_only: bool,
    retry_as_browser: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let options = Options {
        method,
        default_scheme,
        timeout,
        connect_timeout,
        max_redirects,
        max_concurrent_requests,
        max_requests_per_host,
        user_agent,
        dns_servers,
        public_only,
        retry_as_browser,
    };
    let outcome = py
        .detach(|| check_urls(std::iter::once(Some(url)), &options))
        .map_err(|e| PyRuntimeError::new_err(format!("could not start checking URLs: {e:?}")))?
        .pop()
        .flatten()
        .expect("one non-null value in, one outcome out");
    let out = PyDict::new(py);
    out.set_item("valid", outcome.valid)?;
    out.set_item("resolves", outcome.resolves())?;
    out.set_item("status", outcome.status)?;
    out.set_item("redirected", outcome.redirected)?;
    out.set_item("redirect_count", outcome.redirect_count)?;
    out.set_item("final_url", outcome.final_url)?;
    out.set_item("dns_server", outcome.dns_server)?;
    out.set_item("used_browser", outcome.used_browser)?;
    out.set_item("error", outcome.error)?;
    Ok(out)
}

/// The `polars_urlcheck._internal` extension module.
#[pymodule]
fn _internal(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(check_single_url, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
