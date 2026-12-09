//! Temporary probe: proves that wheels containing wreq build, load and run.

use std::time::Duration;

use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use wreq_util::Emulation;

/// Request a URL the way Chrome would, and return the status.
#[pyfunction]
pub fn probe_browser_status(py: Python<'_>, url: String) -> PyResult<u16> {
    py.detach(|| {
        let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build()?;
        runtime.block_on(async {
            let client = wreq::Client::builder()
                .emulation(Emulation::Chrome149)
                .timeout(Duration::from_secs(10))
                .build()
                .map_err(|error| PyRuntimeError::new_err(format!("{error:?}")))?;
            let response = client
                .get(url)
                .send()
                .await
                .map_err(|error| PyRuntimeError::new_err(format!("{error:?}")))?;
            Ok(response.status().as_u16())
        })
    })
}
