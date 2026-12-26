"""PIN cifrado: DUKPT AES y bloque formato 4 contra los vectores del estándar, y el PIN dentro de una operación.

Los vectores son los del suplemento de ANSI X9.24-3:2017 para una llave base AES-128, tal como los publica el proyecto
abierto openemv/dukpt (test/dukpt_aes128_test.c). La llave, el identificador y la tarjeta son de ejemplo.
"""

from __future__ import annotations

import glob
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from till import dinero, pin as modulo_pin
from till.core import Estado, Solicitud
from till.devices import CodigoTerminacion, Falla, TecladoCifrador
from till.host import FallaEnlace, iso
from till.pin import BloqueInvalido, LlavesAgotadas, LlavesDelTeclado, PinInvalido
from till.red import PIN_DEMO, construir_red, reabrir

from ayudas import CUENTA, PAN, T

BASE = bytes.fromhex("FEDCBA9876543210F1F1F1F1F1F1F1F1")
ID = bytes.fromhex("1234567890123456")
INICIAL = bytes.fromhex("1273671EA26AC29AFA4D1084127652A1")
LLAVES_DE_PIN = [
    "AF8CB133A78F8DC2D1359F18527593FB", "D30BDC73EC9714B000BEC66BDB7B6D09", "7D69F01F3B45449F62C7816ECE723268",
    "91A0588318EC2673214271F70137896E", "35A43BC9EFEB09C756204B57E3FB7D4D", "02DCC6CD1201A3A2CA7099559C862123",
    "6ECF912F3B18CA11A7A27BB60705FD09", "4D9DF3FBEE3448FC3E676D04320A90F5",
]
BLOQUES = [
    "A912150391AB65A67E52883D81CE2D15", "52A00503BD34BA1383F6A7EE9FE2547F", "A5A27E82B43A9A866A93D7ABE89CEF93",
    "71B3D0528669498777555A8BE6698E44", "881A7F77A2E04E5BEA985E342FD0B628", "BDC1C3871AFB0B340AA5B5CEFD08695E",
    "4A8E6B8C7DBEE6CBA6DC774F0CB83396", "8308BB857C17F390369F761F8EB358FA",
]
RELLENO = bytes.fromhex("2F69ADDE2E9E7ACE")  # el que usa el suplemento con PIN 1234 y tarjeta 4111111111111111
# Llaves de derivación (antes de sacar la de PIN) en los contadores donde es fácil equivocarse.
DERIVACION = {
    0x0001FFFE: "E21E8C8D347F8561A2BE752DAA85A111", 0x00020000: "F7AE9025468A25D37B7249CFFED224C8",
    0x00020001: "692C8EA4013645135B36497131DF9D2C", 0xFFFE2000: "48E585B694EB0B18D5C35443E163C0BA",
    0xFFFE4000: "396C2C7CA1EA701C03B86B7D41F0C562", 0xFFFE8000: "0387625F189B58AE03EF0E8CCA41105E",
    0xFFFF0000: "F6BA59389BD14A9855BE9727E7C52E3C",
}


def _ksn(contador: int) -> bytes:
    return ID + contador.to_bytes(4, "big")


# -- el estándar ---------------------------------------------------------------------
def test_la_llave_inicial_es_la_del_estandar():
    assert modulo_pin.llave_inicial(BASE, ID) == INICIAL


def test_el_teclado_y_el_banco_sacan_las_llaves_del_estandar():
    teclado = LlavesDelTeclado(INICIAL, ID)
    for n, esperada in enumerate(LLAVES_DE_PIN, start=1):
        llave, ksn = teclado.siguiente()
        assert ksn == _ksn(n)
        assert llave.hex().upper() == esperada == modulo_pin.llave_de_pin(BASE, ksn).hex().upper()


def test_el_bloque_de_pin_es_el_del_estandar():
    for llave, esperado in zip(LLAVES_DE_PIN, BLOQUES, strict=True):
        bloque = modulo_pin.cifrar_bloque(bytes.fromhex(llave), "1234", PAN, RELLENO)
        assert bloque.hex().upper() == esperado
        assert modulo_pin.descifrar_bloque(bytes.fromhex(llave), bloque, PAN) == "1234"


@pytest.mark.parametrize("contador,derivacion", DERIVACION.items(), ids=lambda v: f"{v:08X}" if isinstance(v, int) else "")
def test_contadores_altos_segun_el_estandar(contador, derivacion):
    esperada = modulo_pin._derivar(bytes.fromhex(derivacion), modulo_pin._USO_PIN, modulo_pin._contexto(ID, contador))
    assert modulo_pin.llave_de_pin(BASE, _ksn(contador)) == esperada


# -- el teclado: una llave por operación y ninguna guardada ------------------------------
def _teclado_en(contador: int) -> LlavesDelTeclado:
    """El teclado como queda después de usar ``contador``, sin pasar por todas las anteriores."""
    t = LlavesDelTeclado(INICIAL, ID)
    recorrido = 0
    for bit in reversed(range(32)):
        if contador >> bit & 1:
            recorrido |= 1 << bit
            llave = t._futuras.pop(bit)
            for menor in range(bit):
                t._futuras.pop(menor, None)
            if recorrido.bit_count() < 16:
                t._preparar(llave, recorrido, bit)
    t.contador = contador
    return t


@settings(max_examples=60, deadline=None)
@given(st.integers(1, 0xFFFF0000 - 1).filter(lambda n: n.bit_count() <= 16))
def test_en_cualquier_punto_el_banco_calcula_la_llave_que_sigue(contador):
    llave, ksn = _teclado_en(contador).siguiente()
    siguiente = int.from_bytes(ksn[8:], "big")
    assert siguiente > contador and siguiente.bit_count() <= 16
    assert modulo_pin.llave_de_pin(BASE, ksn) == llave


def test_el_teclado_salta_los_contadores_que_el_estandar_no_permite():
    assert _teclado_en(0x0001FFFE).siguiente()[1] == _ksn(0x00020000)  # 0x1FFFF tiene 17 bits en 1


def test_al_agotar_sus_llaves_el_teclado_se_detiene():
    with pytest.raises(LlavesAgotadas):
        _teclado_en(0xFFFF0000).siguiente()


def test_lo_que_queda_en_el_teclado_no_recupera_llaves_usadas():
    teclado = LlavesDelTeclado(INICIAL, ID)
    usadas = {teclado.siguiente()[0] for _ in range(200)}
    assert len(usadas) == 200  # ninguna se repite
    guardadas = set(teclado._futuras.values())
    assert INICIAL not in guardadas
    # Con todo lo que quedó guardado se derivan todas las llaves de los contadores ya usados, y ninguna coincide.
    posibles = {modulo_pin._derivar(g, modulo_pin._USO_PIN, modulo_pin._contexto(ID, n)) for g in guardadas for n in range(1, 201)}
    assert usadas.isdisjoint(posibles)
    assert INICIAL.hex() not in repr(teclado) and all(g.hex() not in repr(teclado) for g in guardadas)


# -- el bloque ----------------------------------------------------------------------
@given(st.text("0123456789", min_size=4, max_size=12), st.text("0123456789", min_size=13, max_size=19))
def test_cualquier_pin_y_tarjeta_van_y_vuelven(pin, pan):
    llave = bytes.fromhex(LLAVES_DE_PIN[0])
    assert modulo_pin.descifrar_bloque(llave, modulo_pin.cifrar_bloque(llave, pin, pan), pan) == pin


def test_el_mismo_pin_nunca_da_el_mismo_bloque():
    llave = bytes.fromhex(LLAVES_DE_PIN[0])
    assert len({modulo_pin.cifrar_bloque(llave, "1234", PAN) for _ in range(50)}) == 50


def test_un_bloque_no_sirve_con_otra_tarjeta_ni_con_otra_llave_ni_alterado():
    llave = bytes.fromhex(LLAVES_DE_PIN[0])
    bloque = modulo_pin.cifrar_bloque(llave, "1234", PAN, RELLENO)
    alterado = bytes([bloque[0] ^ 1]) + bloque[1:]
    for otra_llave, otro_bloque, pan in ((llave, bloque, "5555555555554444"), (llave, alterado, PAN),
                                         (bytes.fromhex(LLAVES_DE_PIN[1]), bloque, PAN), (llave, bloque[:8], PAN)):
        with pytest.raises(BloqueInvalido):
            modulo_pin.descifrar_bloque(otra_llave, otro_bloque, pan)


@pytest.mark.parametrize("pin", ["", "123", "1234567890123", "12a4", "١٢٣٤", "12 4"])
def test_un_pin_mal_formado_se_rechaza_sin_repetirlo(pin):
    with pytest.raises(PinInvalido) as e:
        modulo_pin.validar(pin)
    assert not pin or pin not in str(e.value)


# -- el PIN dentro de una operación ------------------------------------------------------
@pytest.fixture
def red(tmp_path):
    r = construir_red(tmp_path / "pin.sqlite3", cajeros=1)
    yield r
    r.cerrar()


@pytest.fixture
def mensajes(red):
    """Las 0200 tal como salen del cajero, antes de que la traza las limpie."""
    enviados = []
    original = red.cliente.transporte.enviar

    async def enviar(raw, timeout):
        enviados.append(iso.decodificar(raw))
        return await original(raw, timeout)

    red.cliente.transporte.enviar = enviar
    return enviados


def _retiro(llave="r", pesos=500):
    return Solicitud("retiro", llave, monto=dinero.pesos(pesos))


def test_el_pin_correcto_autoriza_y_viaja_cifrado(red, mensajes, correr):
    r = correr(red.cajero(T).operar(_retiro(), pan=PAN, pin=PIN_DEMO))
    assert r.estado == Estado.CONFIRMADA
    m = mensajes[0]
    assert len(m["52"]) == 32 and len(m["62"]) == 24
    otro = correr(red.cajero(T).operar(_retiro("r2"), pan=PAN, pin=PIN_DEMO))
    assert otro.estado == Estado.CONFIRMADA
    assert mensajes[1]["52"] != m["52"] and mensajes[1]["62"] != m["62"]  # mismo PIN, otra llave y otro bloque


def test_un_pin_equivocado_se_rechaza_con_55_sin_mover_dinero(red, correr):
    saldo, efectivo = red.host.saldo(CUENTA), red.hardware[T].reciclador.valor_total()
    r = correr(red.cajero(T).operar(_retiro(), pan=PAN, pin="9999"))
    assert (r.estado, r.respuesta, r.entregado) == (Estado.RECHAZADA, "55", 0)
    assert red.host.saldo(CUENTA) == saldo and red.hardware[T].reciclador.valor_total() == efectivo
    assert red.bitacora.reversas_pendientes() == []


def test_al_tercer_pin_equivocado_la_tarjeta_queda_bloqueada(red, correr):
    codigos = [correr(red.cajero(T).operar(_retiro(f"r{i}"), pan=PAN, pin="9999")).respuesta for i in range(3)]
    assert codigos == ["55", "55", "75"]
    assert correr(red.cajero(T).operar(_retiro("bien"), pan=PAN, pin=PIN_DEMO)).respuesta == "75"  # ni con el correcto
    otra = correr(red.cajero(T).operar(_retiro("otra"), pan="4012888888881881", pin=PIN_DEMO))
    assert otra.estado == Estado.CONFIRMADA  # las demás tarjetas siguen igual


def test_un_pin_correcto_borra_los_intentos_anteriores(red, correr):
    secuencia = ["9999", "9999", PIN_DEMO, "9999", "9999", PIN_DEMO]
    codigos = [correr(red.cajero(T).operar(_retiro(f"r{i}"), pan=PAN, pin=p)).respuesta for i, p in enumerate(secuencia)]
    assert codigos == ["55", "55", "00", "55", "55", "00"]


def test_una_solicitud_repetida_no_gasta_otro_intento(red, mensajes, correr):
    correr(red.cajero(T).operar(_retiro(), pan=PAN, pin="9999"))
    token = red.tokenizador.token(PAN)
    assert red.host.boveda.fallidos[token] == 1
    # La red retransmite la misma 0200: el banco contesta lo mismo sin contarla de nuevo.
    respuesta = iso.decodificar(correr(red.host.procesar(iso.codificar(mensajes[0]))))
    assert respuesta["39"] == "55" and red.host.boveda.fallidos[token] == 1
    # Y el cliente que repite la llave de idempotencia recibe la operación original, aunque ahora teclee bien.
    repetida = correr(red.cajero(T).operar(_retiro(), pan=PAN, pin=PIN_DEMO))
    assert repetida.repetida and repetida.respuesta == "55" and len(mensajes) == 1


def test_un_bloque_copiado_no_autoriza_otra_operacion(red, mensajes, correr):
    correr(red.cajero(T).operar(_retiro(), pan=PAN, pin=PIN_DEMO))
    saldo = red.host.saldo(CUENTA)
    copia = mensajes[0] | {"11": "000099"}  # otra operación con el PIN cifrado de la primera
    red.host.validar_criptograma = False
    assert iso.decodificar(correr(red.host.procesar(iso.codificar(copia))))["39"] == "81"
    assert red.host.saldo(CUENTA) == saldo


def test_el_banco_no_acepta_una_operacion_sin_pin(red, mensajes, correr):
    correr(red.cajero(T).operar(_retiro(), pan=PAN, pin=PIN_DEMO))
    red.host.validar_criptograma = False
    sin_pin = {k: v for k, v in mensajes[0].items() if k not in ("52", "62")} | {"11": "000098"}
    assert iso.decodificar(correr(red.host.procesar(iso.codificar(sin_pin))))["39"] == "12"
    ajeno = mensajes[0] | {"11": "000097", "62": "FF" * 8 + "00000001"}
    assert iso.decodificar(correr(red.host.procesar(iso.codificar(ajeno))))["39"] == "81"  # teclado que no es de la red


@pytest.mark.parametrize("como", ["no_teclea", "tiempo_agotado"])
def test_sin_pin_se_cancela_antes_de_contar_billetes_o_hablar_con_el_banco(red, mensajes, correr, como):
    if como == "tiempo_agotado":
        red.hardware[T].teclado.fallas.programar(Falla.TIEMPO_AGOTADO, "Keyboard.PinEntry")
    pin = PIN_DEMO if como == "tiempo_agotado" else None
    r = correr(red.cajero(T).operar(Solicitud("deposito", "d", billetes={500: 2}), pan=PAN, pin=pin))
    assert (r.estado, r.motivo) == (Estado.CANCELADA, "no se tecleó el PIN a tiempo")
    assert mensajes == [] and red.hardware[T].reciclador.valor_total() == dinero.valor(red.hardware[T].reciclador.inventario()["casetes"])
    assert not red.cajero(T).lector.con_tarjeta  # y se devuelve la tarjeta


def test_si_el_teclado_agota_sus_llaves_el_deposito_se_devuelve(red, mensajes, correr):
    red.hardware[T].teclado._llaves = _teclado_en(0xFFFF0000)
    antes = red.hardware[T].reciclador.valor_total()
    r = correr(red.cajero(T).operar(Solicitud("deposito", "d", billetes={500: 2}), pan=PAN, pin=PIN_DEMO))
    assert (r.estado, r.motivo) == (Estado.CANCELADA, "PIN: keyExhausted")
    assert mensajes == [] and red.hardware[T].reciclador.valor_total() == antes


# -- el PIN no queda en ningún lado ----------------------------------------------------
def test_el_pin_no_queda_en_la_base_ni_en_la_traza_ni_en_los_eventos(tmp_path, correr):
    pin = "739182"  # largo y poco común: si aparece en algún lado, no es casualidad
    red = construir_red(tmp_path / "rastro.sqlite3", cajeros=1)
    red.host.alta_tarjeta(PAN, CUENTA, pin)
    bloques = []
    original = red.cliente.transporte.enviar

    async def enviar(raw, timeout):
        bloques.append(iso.decodificar(raw).get("52"))
        return await original(raw, timeout)

    red.cliente.transporte.enviar = enviar
    red.transporte.programar(FallaEnlace.RESPUESTA_PERDIDA, "0200")
    ops = [correr(red.cajero(T).operar(_retiro(f"r{i}"), pan=PAN, pin=p)) for i, p in enumerate([pin, "739183", pin])]
    assert [o.estado for o in ops] == [Estado.REVERTIDA, Estado.RECHAZADA, Estado.CONFIRMADA]
    disco = b"".join(Path(a).read_bytes() for a in glob.glob(red.ruta_db + "*"))
    c = red.cajero(T)
    visible = repr((red.traza.listar(), [r.como_dict() for r in ops], c.teclado, vars(red.host.boveda), c.impresora.comprobantes,
                    [e for d in c.dispositivos.values() for e in d.eventos_recientes], c.teclado.estado()))
    for secreto in (pin, "739183", *filter(None, bloques)):  # el bloque tampoco, aunque vaya cifrado
        assert secreto.encode() not in disco and secreto not in visible
    assert all("52" not in m["solicitud"] for m in red.traza.listar())
    assert c.teclado._pin is None and c.teclado._teclado is None
    red.cerrar()


def test_un_corte_de_energia_borra_el_pin_del_teclado(red, correr):
    teclado: TecladoCifrador = red.hardware[T].teclado
    teclado.teclear(PIN_DEMO)
    assert correr(teclado.ejecutar("Keyboard.PinEntry")).datos == {"digitos": 4}
    teclado._apagar()
    correr(teclado.encender())
    t = correr(teclado.ejecutar("PinPad.GetPinBlock", pan=PAN))
    assert (t.codigo, t.error) == (CodigoTerminacion.ERROR_COMANDO, "noPin")


def test_al_reiniciar_el_cajero_el_teclado_no_repite_llaves(red, mensajes, correr):
    correr(red.cajero(T).operar(_retiro("a"), pan=PAN, pin=PIN_DEMO))
    nueva = reabrir(red)
    red.db, vieja = nueva.db, red.db  # el fixture cierra la base que quedó abierta
    assert vieja is not nueva.db
    r = correr(nueva.cajero(T).operar(_retiro("b"), pan=PAN, pin=PIN_DEMO))
    assert r.estado == Estado.CONFIRMADA and nueva.hardware[T].teclado._llaves.contador == 2


def test_un_error_de_la_api_no_repite_la_tarjeta_ni_el_pin(tmp_path):
    from fastapi.testclient import TestClient

    from till.api.app import crear_app

    pin = "739182"
    with TestClient(crear_app(tmp_path / "api.sqlite3", cajeros=1, reenvio_en_fondo=False)) as c:
        ruta = f"/cajeros/{T}/operaciones"
        for cuerpo in ({"pan": PAN, "pin": pin}, {"tipo": "otro", "pan": PAN, "pin": pin},
                       {"tipo": "retiro", "pan": PAN, "pin": [pin], "monto_pesos": 100},
                       {"tipo": "retiro", "pan": PAN, "pin": pin + "A", "monto_pesos": 100}):
            r = c.post(ruta, json=cuerpo, headers={"Idempotency-Key": "k"})
            assert r.status_code == 422 and pin not in r.text and PAN not in r.text, r.text
        assert c.get(ruta).json() == []  # nada empezó
