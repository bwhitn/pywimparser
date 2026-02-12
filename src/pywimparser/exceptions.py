"""Exceptions raised by :mod:`pywimparser`."""

from __future__ import annotations


class WimParserError(Exception):
    """Base class for all parser errors."""


class InvalidWimError(WimParserError):
    """Raised when the input does not match the WIM file format."""


class UnsupportedFeatureError(WimParserError):
    """Raised when a WIM feature is not supported by the active backend."""


class ExternalToolError(WimParserError):
    """Raised when an optional external helper command fails."""


class ExtractionError(WimParserError):
    """Raised when extraction cannot be completed."""
