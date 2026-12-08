"""Type stubs for the compiled extension."""

from polars_urlcheck._expr import CheckOptions, CheckResult

from typing_extensions import Unpack

__version__: str

def check_single_url(url: str, **options: Unpack[CheckOptions]) -> CheckResult:
    """Check one URL with a complete, validated set of options.

    Parameters
    ----------
    url : str
        The URL.
    **options : Unpack[CheckOptions]
        Every option of `polars_urlcheck.check`.

    Returns
    -------
    CheckResult
        The fields of the `check` struct.
    """
