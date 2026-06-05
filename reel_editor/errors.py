class ReelEditorError(RuntimeError):
    """Base error for user-facing reel editor failures."""


class ExternalToolError(ReelEditorError):
    """Raised when an external command is missing or fails."""
