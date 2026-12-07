class ReviewFinderError(Exception):
    """Base class for every error raised by the review finder."""


class SourceError(ReviewFinderError):
    """A review source failed; carries the source name and a human-readable message."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source
        self.message = message


class ProductNotFound(ReviewFinderError):
    """The product could not be identified from the given URL."""


class LoginRequired(ReviewFinderError):
    """The page needs a signed-in session that is not available."""


class CaptchaDetected(ReviewFinderError):
    """A CAPTCHA was shown; the run stops and never tries to get past it."""


class BrowserError(ReviewFinderError):
    """The dedicated browser could not be started, reached or driven."""


class ModelUnavailable(ReviewFinderError):
    """The local model cannot be reached or is not installed under the configured name."""
