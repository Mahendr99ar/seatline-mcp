# seatline-mcp

A read-only [MCP](https://modelcontextprotocol.io) server that gives an AI agent standard access to live
data from [Seatline](https://github.com/Mahendr99ar/seatline), my flight booking system: flights, seat
availability and a customer's bookings.

The question it answers: how does a support chatbot look up "where is my booking?" without a one-off
glue script per question. The agent calls one tool and gets a typed answer, including what the status
means, what the customer can do next and whether their money was charged or refunded.

## Tools

| Tool | Returns |
|---|---|
| `list_airports` | Airport codes and cities, to turn "Mumbai" into `BOM` |
| `search_flights(origin, destination, date)` | Flights on a route for one day, with seats left and the cheapest price |
| `get_seat_availability(flight_id, cabin?)` | Free seats per cabin, and up to 30 free seat numbers |
| `list_my_bookings` | The signed-in customer's bookings, newest first |
| `get_booking_status(booking_id)` | Status in plain words, next step, money state, passengers and the timeline |

All five are marked read-only. Money is returned in rupees and times in India time, because that is how
a customer asks.

## Why read-only

An agent that can look things up but not book or cancel cannot spend a customer's money by mistake.
Writes would belong behind a separate confirmation step, so they are not here.

## What `get_booking_status` adds

Seatline's raw API returns `"status": "PAYING"`. A support agent needs more than that:

```
status:     PAYING
meaning:    Payment was taken and the seats are being confirmed.
next_step:  Nothing to do. A background reconciler finishes it automatically and the card is charged
            once. If it stays here for a long time, escalate to support.
money:      Charged.
```

The meanings are written from Seatline's booking state machine (`src/bookings/saga.ts`), one entry for
each of the 10 statuses. `money` is read from the booking's own payment and refund ids, not from the
status, so the two cannot disagree.

## Tests

33 tests, all passing:

- **27 unit tests** run against a fake gateway on `httpx.MockTransport`, with no network. They cover the
  tool schemas, rupee and India-time conversion, input validation (bad input is refused before any
  request is made), all 10 statuses, the money state, token expiry (one fresh sign-in, then an error),
  a wrong password never being echoed back, and readable messages for rate limits, timeouts, outages
  and 500s.
- **6 end-to-end tests** start the real server over stdio with the official MCP client and talk to a real
  running Seatline stack (4 services, Postgres, RabbitMQ). They book, pay, decline a card and cancel
  through Seatline's own API, and check that the tool explains each state correctly. They also check
  that one customer cannot read another's booking.

```bash
pip install -e ".[dev]"
pytest -m "not live"                              # 27 unit tests
SEATLINE_URL=http://localhost:8080 pytest         # all 33, needs a running Seatline
```

Each tool call took about 5 ms at p50 and under 9 ms at p95 over stdio (100 calls each, everything on
one machine, so this is the server's own overhead and not network time).

## Use it

```bash
pip install -e .
export SEATLINE_URL=http://localhost:8080
export SEATLINE_EMAIL=you@example.com        # the customer the agent acts for
export SEATLINE_PASSWORD=...
seatline-mcp                                 # speaks MCP over stdio
```

Claude Code: `claude mcp add seatline -- seatline-mcp` (with the three variables set).
Claude Desktop: see `examples/claude_desktop_config.json`.

The server signs in as one customer, so "my bookings" means that customer's. Seatline checks the token on
every call, so the server never sees anyone else's data.

## What this does not include

No LLM agent or eval on top. The tests use the official MCP client, not a model, so I can show that the
tools return the right typed data but not how often a particular model picks the right tool. That is the
next step: a small LangGraph agent and a set of questions with the expected tool call for each.
See [docs/decisions.md](docs/decisions.md) for the design choices and what testing caught.
