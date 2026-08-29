"""
Error hierarchy for the universal video downloader.

All domain errors derive from :class:`DownloaderError` so that callers
can catch a single base class, while still being able to differentiate
between specific failure modes (auth, rate limiting, network, storage...).
"""


class DownloaderError(Exception):
    """Base class for every error raised by the downloader package."""

    #: HTTP status code that best represents this error in the REST API.
    status_code = 500

    def __init__(self, message: str, *, platform: str | None = None) -> None:
        self.platform = platform
        super().__init__(message)

    def to_dict(self) -> dict:
        """Serialisable representation for API responses."""
        return {
            "error": self.__class__.__name__,
            "message": str(self),
            "platform": self.platform,
        }


class InvalidURLError(DownloaderError):
    """The URL provided is malformed or not a valid HTTP(S) URL."""

    status_code = 400


class UnsupportedPlatformError(DownloaderError):
    """The URL points to a platform this system does not support."""

    status_code = 422


class AuthenticationError(DownloaderError):
    """Authentication failed (missing/invalid cookies, login failure...)."""

    status_code = 401


class ContentNotFoundError(DownloaderError):
    """The requested media content does not exist (404)."""

    status_code = 404


class PrivateContentError(DownloaderError):
    """The content is private and cannot be accessed."""

    status_code = 403


class AgeRestrictedError(DownloaderError):
    """The content is age-restricted and requires authentication."""

    status_code = 403


class NetworkTimeoutError(DownloaderError):
    """A network request timed out."""

    status_code = 504


class RateLimitError(DownloaderError):
    """The platform rate-limited our requests."""

    status_code = 429


class StorageError(DownloaderError):
    """There was a problem writing to the output directory / storage."""

    status_code = 507


class MetadataExtractionError(DownloaderError):
    """Metadata could not be extracted from the given URL."""

    status_code = 502


class NoMediaFoundError(DownloaderError):
    """The page exists but no downloadable media stream was found."""

    status_code = 404

