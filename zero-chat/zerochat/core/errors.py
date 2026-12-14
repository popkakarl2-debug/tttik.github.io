class CommandError(Exception):
    """Ошибка, текст которой показывается пользователю."""

    def __init__(self, text: str, *, silent: bool = False):
        super().__init__(text)
        self.text = text
        self.silent = silent
