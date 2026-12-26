"""Teclado cifrador (EPP) simulado.

El PIN entra por las teclas y sólo sale cifrado: el resto del cajero ve cuántos dígitos se teclearon y, después, un
bloque que no puede abrir. El PIN vive en la memoria del teclado desde que se teclea hasta que se cifra; se borra al
usarlo, al terminar la operación y con un corte de energía.
"""

from __future__ import annotations

from typing import Any

from till import pin as cifrado
from till.devices.base import (
    CodigoTerminacion as C,
    Dispositivo,
    Falla,
    FallaProgramada,
    Terminacion,
)


class TecladoCifrador(Dispositivo):
    clase = "PinPad"
    FALLAS_SOPORTADAS = {"Keyboard.PinEntry": {Falla.TIEMPO_AGOTADO}}

    def __init__(self, ident: str, id_inicial: bytes, llave_inicial: bytes, latencia: float = 0.0):
        super().__init__(ident, latencia)
        self._llaves = cifrado.LlavesDelTeclado(llave_inicial, id_inicial)
        self._teclado: str | None = None  # lo que el cliente tecleó y nadie ha pedido todavía
        self._pin: str | None = None

    def __repr__(self) -> str:  # nunca imprimir el PIN ni las llaves
        return f"TecladoCifrador({self.ident})"

    def teclear(self, pin: str) -> None:
        """Acto físico simulado: el cliente teclea su PIN."""
        cifrado.validar(pin)
        self._teclado = pin

    def olvidar(self) -> None:
        self._teclado = self._pin = None

    async def _cmd_Keyboard_PinEntry(self, id_sol: int, datos: dict, falla: FallaProgramada | None) -> Terminacion:
        cmd = "Keyboard.PinEntry"
        if falla or self._teclado is None:
            self.olvidar()
            return Terminacion(cmd, id_sol, C.TIEMPO_AGOTADO, "timeOut")
        self._pin, self._teclado = self._teclado, None
        for _ in self._pin:
            self._emitir("Keyboard.KeyEvent", {}, id_sol)  # una tecla, sin decir cuál
        return Terminacion(cmd, id_sol, C.EXITO, datos={"digitos": len(self._pin)})

    async def _cmd_PinPad_GetPinBlock(self, id_sol: int, datos: dict, falla: FallaProgramada | None) -> Terminacion:
        cmd = "PinPad.GetPinBlock"
        if self._pin is None:
            return Terminacion(cmd, id_sol, C.ERROR_COMANDO, "noPin")
        try:
            llave, ksn = self._llaves.siguiente()
            bloque = cifrado.cifrar_bloque(llave, self._pin, str(datos["pan"]))
        except cifrado.LlavesAgotadas:
            return Terminacion(cmd, id_sol, C.ERROR_COMANDO, "keyExhausted")
        finally:
            self.olvidar()
        return Terminacion(cmd, id_sol, C.EXITO, datos={"bloque": bloque.hex().upper(), "ksn": ksn.hex().upper()})

    def _apagar(self) -> None:
        self.olvidar()
        super()._apagar()

    async def encender(self) -> dict[str, Any]:
        self.olvidar()
        return await super().encender()
