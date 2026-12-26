"""PIN cifrado de punta a punta: una llave distinta por operación y el bloque de PIN que viaja al banco.

Dos estándares, sobre el AES de ``cryptography`` (OpenSSL); aquí no se inventa ningún cifrado:

* **DUKPT con AES** (ANSI X9.24-3): el teclado recibe una sola llave inicial y de ella saca una llave por operación.
  Al usarla la borra, así que quien abra el teclado mañana no puede leer los PIN de hoy. El banco guarda la llave
  base y con el número de llave (KSN) que acompaña al mensaje calcula la misma.
* **Bloque de PIN formato 4** (ISO 9564-1): el PIN se cifra junto con el número de tarjeta y un relleno al azar. El
  mismo PIN da un bloque distinto cada vez, y un bloque no sirve con otra tarjeta.

Las dos partes se comprueban contra los vectores del suplemento de X9.24-3 (``tests/test_pin.py``). Lo que esto no
es: un teclado certificado. En un cajero de verdad este código vive dentro de un EPP (PCI PTS) y las llaves del
banco dentro de un HSM; en Till son objetos de Python en la misma máquina.
"""

from __future__ import annotations

import os

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

LARGO_BLOQUE = 16
LARGO_ID_INICIAL = 8  # identificador de la llave base (4) + identificador del teclado (4)
LARGO_KSN = LARGO_ID_INICIAL + 4  # identificador inicial + contador de operaciones
MIN_PIN, MAX_PIN = 4, 12

_AES128 = 0x0002
_USO_PIN = 0x1000
_USO_DERIVAR = 0x8000
_USO_DERIVAR_INICIAL = 0x8001
_BITS_CONTADOR = 32
_MAX_CONTADOR = (1 << _BITS_CONTADOR) - 1
_MAX_BITS_ENCENDIDOS = 16  # X9.24-3: los contadores con más de 16 bits en 1 se saltan


class PinInvalido(ValueError):
    """El PIN no tiene entre 4 y 12 dígitos. El mensaje nunca dice lo que se tecleó."""


class BloqueInvalido(ValueError):
    """El bloque no se descifra en un PIN: otra llave, otra tarjeta o datos alterados."""


class LlavesAgotadas(RuntimeError):
    """El teclado ya usó todas las llaves que salen de su llave inicial."""


def validar(pin: str) -> None:
    if not (MIN_PIN <= len(pin) <= MAX_PIN and pin.isascii() and pin.isdigit()):
        raise PinInvalido(f"el PIN lleva de {MIN_PIN} a {MAX_PIN} dígitos")


# -- AES de un solo bloque --------------------------------------------------------
# Los dos estándares piden AES sobre un bloque de 16 bytes. CBC con el vector en ceros es exactamente eso cuando hay
# un solo bloque: no hay un segundo bloque que encadenar.
def _cifrar(llave: bytes, bloque: bytes) -> bytes:
    c = Cipher(algorithms.AES(llave), modes.CBC(bytes(LARGO_BLOQUE))).encryptor()
    return c.update(bloque) + c.finalize()


def _descifrar(llave: bytes, bloque: bytes) -> bytes:
    d = Cipher(algorithms.AES(llave), modes.CBC(bytes(LARGO_BLOQUE))).decryptor()
    return d.update(bloque) + d.finalize()


def _xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b, strict=True))


# -- DUKPT con AES-128 (ANSI X9.24-3) -----------------------------------------------
def _derivar(llave: bytes, uso: int, contexto: bytes) -> bytes:
    """``contexto`` son los últimos 8 bytes: el identificador inicial, o teclado + contador."""
    datos = b"\x01\x01" + uso.to_bytes(2, "big") + _AES128.to_bytes(2, "big") + (128).to_bytes(2, "big") + contexto
    return _cifrar(llave, datos)


def _contexto(id_inicial: bytes, contador: int) -> bytes:
    return id_inicial[4:] + contador.to_bytes(4, "big")


def llave_inicial(llave_base: bytes, id_inicial: bytes) -> bytes:
    """La única llave que se carga en el teclado. La calcula el banco."""
    if len(id_inicial) != LARGO_ID_INICIAL:
        raise ValueError(f"el identificador inicial mide {LARGO_ID_INICIAL} bytes")
    return _derivar(llave_base, _USO_DERIVAR_INICIAL, id_inicial)


def llave_de_pin(llave_base: bytes, ksn: bytes) -> bytes:
    """Lado del banco: la llave de una operación, a partir de la llave base y del KSN del mensaje."""
    id_inicial, contador = leer_ksn(ksn)
    llave = llave_inicial(llave_base, id_inicial)
    recorrido = 0
    for i in reversed(range(_BITS_CONTADOR)):
        if contador >> i & 1:
            recorrido |= 1 << i
            llave = _derivar(llave, _USO_DERIVAR, _contexto(id_inicial, recorrido))
    return _derivar(llave, _USO_PIN, _contexto(id_inicial, contador))


def leer_ksn(ksn: bytes) -> tuple[bytes, int]:
    if len(ksn) != LARGO_KSN:
        raise ValueError(f"el KSN mide {LARGO_KSN} bytes")
    contador = int.from_bytes(ksn[LARGO_ID_INICIAL:], "big")
    if not contador or contador.bit_count() > _MAX_BITS_ENCENDIDOS:
        raise ValueError("contador que ningún teclado produce")
    return ksn[:LARGO_ID_INICIAL], contador


class LlavesDelTeclado:
    """Lado del teclado: entrega una llave por operación y olvida las que ya usó.

    No guarda la llave inicial. Guarda, por cada bit del contador, la llave de la que saldrán las operaciones que
    faltan; con lo que queda no se puede volver a calcular ninguna anterior.
    """

    def __init__(self, llave_inicial_: bytes, id_inicial: bytes):
        self.id_inicial = id_inicial
        self.contador = 0  # el de la última operación
        self._futuras: dict[int, bytes] = {}  # bit del contador -> llave
        self._preparar(llave_inicial_, 0, _BITS_CONTADOR)

    def __repr__(self) -> str:  # nunca imprimir llaves
        return f"LlavesDelTeclado({self.id_inicial.hex()}, contador={self.contador})"

    def _preparar(self, llave: bytes, contador: int, hasta_bit: int) -> None:
        for i in range(hasta_bit):
            self._futuras[i] = _derivar(llave, _USO_DERIVAR, _contexto(self.id_inicial, contador | 1 << i))

    def siguiente(self) -> tuple[bytes, bytes]:
        """La llave de PIN de la operación que sigue y su KSN. Cada llamada gasta una llave."""
        paso = 1
        if self.contador.bit_count() == _MAX_BITS_ENCENDIDOS:
            paso = self.contador & -self.contador  # los que siguen tendrían 17 bits en 1
        contador = self.contador + paso
        if contador > _MAX_CONTADOR:
            raise LlavesAgotadas("el teclado necesita una llave inicial nueva")
        bit = (contador & -contador).bit_length() - 1
        llave = self._futuras.pop(bit)
        if contador.bit_count() < _MAX_BITS_ENCENDIDOS:
            self._preparar(llave, contador, bit)
        self.contador = contador
        contexto = _contexto(self.id_inicial, contador)
        return _derivar(llave, _USO_PIN, contexto), self.id_inicial + contexto[4:]


# -- bloque de PIN, ISO 9564-1 formato 4 ----------------------------------------------
def _campo_pin(pin: str, relleno: bytes) -> bytes:
    return bytes.fromhex(f"4{len(pin):X}{pin}".ljust(16, "A")) + relleno


def _campo_pan(pan: str) -> bytes:
    pan = pan.zfill(12)
    return bytes.fromhex(f"{len(pan) - 12:X}{pan}".ljust(2 * LARGO_BLOQUE, "0"))


def cifrar_bloque(llave: bytes, pin: str, pan: str, relleno: bytes | None = None) -> bytes:
    """``relleno`` sólo se fija en las pruebas; en operación son 8 bytes al azar."""
    validar(pin)
    relleno = os.urandom(8) if relleno is None else relleno
    return _cifrar(llave, _xor(_cifrar(llave, _campo_pin(pin, relleno)), _campo_pan(pan)))


def descifrar_bloque(llave: bytes, bloque: bytes, pan: str) -> str:
    if len(bloque) != LARGO_BLOQUE:
        raise BloqueInvalido("el bloque de PIN mide 16 bytes")
    campo = _descifrar(llave, _xor(_descifrar(llave, bloque), _campo_pan(pan))).hex().upper()[:16]
    largo = int(campo[1], 16)
    pin, resto = campo[2:2 + largo], campo[2 + largo:]
    if campo[0] != "4" or not MIN_PIN <= largo <= MAX_PIN or not pin.isdigit() or resto.strip("A"):
        raise BloqueInvalido("el bloque no contiene un PIN")
    return pin
