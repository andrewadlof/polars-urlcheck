"""The `.url` expression namespace, registered on import."""

from __future__ import annotations

from polars_urlcheck import _expr

from typing import TYPE_CHECKING, Literal

import polars as pl

if TYPE_CHECKING:
    from typing_extensions import Unpack


@pl.api.register_expr_namespace("url")
class UrlNamespace:
    """URL checking, as `pl.col(...).url.*`."""

    def __init__(self, expr: pl.Expr) -> None:
        """Bind the namespace to an expression.

        Parameters
        ----------
        expr : pl.Expr
            The string expression the namespace methods operate on.
        """
        self._expr = expr

    def check(self, **options: Unpack[_expr.CheckOptions]) -> pl.Expr:
        """Request each URL and report where it leads.

        Sends requests, as described in `polars_urlcheck.check`.

        Parameters
        ----------
        **options : Unpack[_expr.CheckOptions]
            As for `polars_urlcheck.check`.

        Returns
        -------
        pl.Expr
            Struct describing where each URL leads.
        """
        return _expr.check(self._expr, **options)

    def resolves(self, **options: Unpack[_expr.CheckOptions]) -> pl.Expr:
        """Whether each URL resolves.

        Sends requests, as described in `polars_urlcheck.check`.

        Parameters
        ----------
        **options : Unpack[_expr.CheckOptions]
            As for `polars_urlcheck.check`.

        Returns
        -------
        pl.Expr
            Boolean column named `resolves`.
        """
        return _expr.resolves(self._expr, **options)

    def status(self, **options: Unpack[_expr.CheckOptions]) -> pl.Expr:
        """Get the last HTTP status for each URL.

        Sends requests, as described in `polars_urlcheck.check`.

        Parameters
        ----------
        **options : Unpack[_expr.CheckOptions]
            As for `polars_urlcheck.check`.

        Returns
        -------
        pl.Expr
            UInt32 column named `status`.
        """
        return _expr.status(self._expr, **options)

    def redirected(self, **options: Unpack[_expr.CheckOptions]) -> pl.Expr:
        """Whether each URL leads to a different one.

        Sends requests, as described in `polars_urlcheck.check`.

        Parameters
        ----------
        **options : Unpack[_expr.CheckOptions]
            As for `polars_urlcheck.check`.

        Returns
        -------
        pl.Expr
            Boolean column named `redirected`.
        """
        return _expr.redirected(self._expr, **options)

    def final_url(self, **options: Unpack[_expr.CheckOptions]) -> pl.Expr:
        """Where each URL ends up.

        Sends requests, as described in `polars_urlcheck.check`.

        Parameters
        ----------
        **options : Unpack[_expr.CheckOptions]
            As for `polars_urlcheck.check`.

        Returns
        -------
        pl.Expr
            String column named `final_url`.
        """
        return _expr.final_url(self._expr, **options)

    def is_valid(
        self, *, default_scheme: Literal["https", "http"] | None = "https"
    ) -> pl.Expr:
        """Whether each value is an `http(s)` URL, without requesting it.

        Parameters
        ----------
        default_scheme : Literal["https", "http"] | None, default "https"
            Scheme for values without one. `None` makes those invalid.

        Returns
        -------
        pl.Expr
            Boolean column, named after the input.
        """
        return _expr.is_valid(self._expr, default_scheme=default_scheme)
