class Reject(ValueError):
    """An input or verification gate failed a named policy check."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(code, detail)
