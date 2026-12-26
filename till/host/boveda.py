"""Bóveda de llaves del banco (HSM simulado): el único lugar donde un PIN se descifra.

Guarda la llave base de los teclados y, por tarjeta, un valor de verificación (CMAC del número y del PIN): el banco
tampoco guarda el PIN. Las llaves se generan al crear la bóveda y viven sólo en memoria.

Con cada tarjeta lleva la cuenta de PIN equivocados seguidos: al tercero la bloquea, y ya bloqueada no se abre ni con
el PIN correcto.
"""

from __future__ import annotations

import hmac
import itertools
import os
from enum import StrEnum

from cryptography.hazmat.primitives.ciphers.algorithms import AES
from cryptography.hazmat.primitives.cmac import CMAC

from till import pin as cifrado

MAX_INTENTOS = 3


class VeredictoPin(StrEnum):
    CORRECTO = "correcto"
    INCORRECTO = "incorrecto"
    BLOQUEADA = "bloqueada"
    ILEGIBLE = "ilegible"  # el bloque no se pudo descifrar, o su llave ya se había usado


class BovedaPin:
    def __init__(self) -> None:
        self._base = os.urandom(16)
        self._verificacion = os.urandom(16)
        self._id_base = os.urandom(4)
        self._numeros = itertools.count(1)
        self._ultimo_contador: dict[bytes, int] = {}  # por teclado
        self._valores: dict[str, bytes] = {}  # token de la tarjeta -> valor de verificación
        self.fallidos: dict[str, int] = {}  # token -> PIN equivocados seguidos

    # -- teclados -------------------------------------------------------------------
    def cargar_teclado(self) -> tuple[bytes, bytes]:
        """Da de alta un teclado: su identificador y su llave inicial.

        En una red real esa llave no viaja así: se inyecta en un cuarto seguro o se carga a distancia (TR-34).
        """
        id_inicial = self._id_base + next(self._numeros).to_bytes(4, "big")
        self._ultimo_contador[id_inicial] = 0
        return id_inicial, cifrado.llave_inicial(self._base, id_inicial)

    # -- PIN ------------------------------------------------------------------------
    def _valor(self, pan: str, pin: str) -> bytes:
        c = CMAC(AES(self._verificacion))
        c.update(f"{pan}|{pin}".encode())
        return c.finalize()

    def alta_pin(self, token: str, pan: str, pin: str) -> None:
        cifrado.validar(pin)
        self._valores[token] = self._valor(pan, pin)
        self.fallidos[token] = 0

    def verificar(self, token: str, pan: str, bloque: str, ksn: str) -> VeredictoPin:
        try:
            ksn_, bloque_ = bytes.fromhex(ksn), bytes.fromhex(bloque)
            id_inicial, contador = cifrado.leer_ksn(ksn_)
        except ValueError:
            return VeredictoPin.ILEGIBLE
        if contador <= self._ultimo_contador.get(id_inicial, contador):
            return VeredictoPin.ILEGIBLE  # teclado desconocido, o un bloque copiado de otra operación
        self._ultimo_contador[id_inicial] = contador
        if self.fallidos.get(token, 0) >= MAX_INTENTOS:
            return VeredictoPin.BLOQUEADA
        try:
            pin = cifrado.descifrar_bloque(cifrado.llave_de_pin(self._base, ksn_), bloque_, pan)
        except cifrado.BloqueInvalido:
            return VeredictoPin.ILEGIBLE
        if hmac.compare_digest(self._valor(pan, pin), self._valores.get(token, b"")):
            self.fallidos[token] = 0
            return VeredictoPin.CORRECTO
        self.fallidos[token] = self.fallidos.get(token, 0) + 1
        return VeredictoPin.BLOQUEADA if self.fallidos[token] >= MAX_INTENTOS else VeredictoPin.INCORRECTO
