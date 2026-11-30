class DmError(Exception):
    """A sanitized error safe to return to clients."""

    def __init__(self, code, message=None):
        self.code = code
        super().__init__(message or code)
