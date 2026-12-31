class ErrorNova(Exception):
    def __init__(self, codigo_http: int, tipo: str, mensaje: str, **extra: object) -> None:
        super().__init__(mensaje)
        self.codigo_http = codigo_http
        self.tipo = tipo
        self.mensaje = mensaje
        self.extra = extra


class NoEncontrado(ErrorNova):
    def __init__(self) -> None:
        super().__init__(404, "no_encontrado", "No lo encontré en tu ámbito.")
