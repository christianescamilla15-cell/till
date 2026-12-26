# Till

[![ci](https://github.com/christianescamilla15-cell/till/actions/workflows/ci.yml/badge.svg)](https://github.com/christianescamilla15-cell/till/actions/workflows/ci.yml)
[![seguridad](https://github.com/christianescamilla15-cell/till/actions/workflows/seguridad.yml/badge.svg)](https://github.com/christianescamilla15-cell/till/actions/workflows/seguridad.yml)

[Español](README.md) · **English**

**A cash machine that doesn't charge you unless it pays out.**

Till is the complete software of a bank's cash machine: it moves the notes, talks to the bank, keeps its own books and
balances them at the end of the day. Everything physical is simulated. What gets tested here is what happens when
something breaks halfway: the bank has already approved, the customer doesn't have the money yet, and the power goes out.

**[Try it in your browser](https://till-cajero.vercel.app/?lang=en)**: set up a failure, make a withdrawal and watch the
messages that travel to the bank.

[![The demo: the machine, the workshop where you break it, and the books](web/capturas/09-ingles.png)](https://till-cajero.vercel.app/?lang=en)

The code and the detailed docs are in Spanish; this page covers what you need to judge the project.

## What it does when something fails

| Failure | The machine | The customer is charged |
|---|---|---|
| The notes jam while being counted | Asks the bank to undo the charge | Nothing |
| Only part of the money comes out | Asks to undo what didn't come out | What they received |
| The power goes out before paying | Undoes the charge when it comes back | Nothing |
| The power goes out after the customer took the money | Records it as paid when it comes back | All of it |
| The bank doesn't confirm that it undid the charge | Repeats the request until it does. The bank refunds once | Nothing |

Each row is a test, and in all of them three counts have to agree: the notes in the machine, the machine's ledger and the
bank's. [All eleven failures](README.md#qué-pasa-con-cada-falla).

## How it is tested

| | |
|---|---|
| Rules | [105 business rules](docs/reglas.md), each with its own test. Another test checks that none is missing |
| State changes | All 144 possible pairs. Whatever isn't allowed is rejected without touching anything |
| Random failures | Sequences of operations with power cuts and lost messages: neither the cash nor the balances go off |
| Many machines | One day of 15,000 machines simulated in 0.77 s, plus 20 running the real program, which must balance |
| What gets published | CI runs everything on the demo's Python version and makes a full withdrawal in a browser |

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest
```

## What it isn't

- **It doesn't control a real cash machine** or accept real cards: only public test numbers.
- **The PIN is encrypted the way the standard asks, but the keypad and the bank's key vault are simulated**: the
  certified devices and the key loading of a real network are missing.
- **The fleet is a model** built on my own assumptions, not on a bank's data.
- **The AI assistant is designed, not built** ([stages, in Spanish](docs/etapas.md)).

## License

MIT. See [LICENSE](LICENSE).
