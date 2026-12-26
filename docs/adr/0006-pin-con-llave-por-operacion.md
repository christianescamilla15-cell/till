# ADR 0006 · El PIN viaja cifrado con una llave por operación

- Estado: aceptada · Fecha: 2026-12-26

## Contexto
Till autorizaba retiros sólo con la tarjeta. En una red real el PIN es lo que separa a quien encontró la tarjeta
de su dueño, y es también el dato más delicado del cajero: ni la aplicación, ni la bitácora, ni la traza deben
verlo jamás. Agregarlo «para que se vea», como un campo de texto que se compara en el banco, enseñaría justo lo
que no se debe hacer.

## Decisión
- **El PIN sólo existe en dos lugares**: el teclado (`till/devices/teclado.py`), que lo recibe y lo cifra, y la
  bóveda del banco (`till/host/boveda.py`), que lo comprueba. La máquina de estados maneja un bloque que no puede
  abrir.
- **Una llave por operación con AES DUKPT** (ANSI X9.24-3). El teclado y el banco sacan la misma llave a partir
  de un contador; el teclado la borra al usarla, y con lo que le queda no se pueden recuperar las anteriores.
- **Bloque de PIN de formato 4** (ISO 9564-1): va ligado al número de tarjeta y lleva azar, así que el mismo PIN
  nunca produce el mismo bloque.
- **El banco no guarda el PIN**, sino un valor de verificación (CMAC). Contesta 55 a un PIN equivocado, 75 al
  tercero seguido y 12 a una operación sin PIN. Un bloque con una llave ya usada se rechaza.
- **La aritmética se comprueba contra el estándar**: `tests/test_pin.py` usa los vectores publicados con ANSI
  X9.24-3, no valores generados por este mismo código.

## Alternativas descartadas
| Alternativa | Por qué no |
|---|---|
| **DUKPT con 3DES y bloque de formato 0** | Es lo que más equipos usan todavía, pero 3DES va de salida y el formato 0 no lleva azar. Para un diseño nuevo se elige AES. |
| **Una llave fija entre teclado y banco** | Quien la obtenga abre todos los PIN pasados y futuros. |
| **Comparar un hash del PIN** | Un PIN de cuatro dígitos tiene 10,000 valores: un hash se revierte al instante si se filtra. |
| **Escribir AES o CMAC a mano, o usar `pycryptodome`** | La criptografía se toma de una biblioteca revisada. `cryptography` es la más usada en Python y Pyodide la trae compilada para el navegador. |

## Consecuencias
- El motor del navegador suma cuatro paquetes (`cryptography`, `cffi`, `pycparser` y `six`): 2.4 MB más en la
  primera visita.
- **El campo 52 ocupa 16 bytes** porque el bloque de formato 4 es de ese tamaño; en ISO 8583:1987 son 8. El número
  de serie de la llave (KSN) va en el campo 62. Las dos cosas son convención de Till: cada red define las suyas.
- Las llaves de la bóveda se generan al arrancar y viven en memoria: al reiniciar la red cambian todas.
- **Sigue siendo una simulación.** El teclado y la bóveda son clases de Python, no un EPP con aprobación PCI PTS
  ni un HSM. No hay carga remota de llaves (TR-31/TR-34), y la llave inicial pasa de la bóveda al teclado en
  memoria. Una tarjeta bloqueada sólo se desbloquea empezando la demo de nuevo.
