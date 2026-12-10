class CompileError(Exception):
    def __init__(self, message, line=None, source="<input>"):
        super().__init__(message)
        self.message, self.line, self.source = message, line, source

    def __str__(self):
        where = self.source if self.line is None else f"{self.source}:{self.line}"
        return f"{where}: {self.message}"
