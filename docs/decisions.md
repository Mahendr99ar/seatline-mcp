# Decisions

## Typed outputs
Every tool returns a Pydantic model, so the agent receives a JSON schema and a wrong field fails in the
server, not in the model's answer. Prices are integers in rupees (the API sends paise) and times are
India time strings, so the model never does unit or timezone arithmetic.

## Errors the model can act on
A failure becomes a short sentence: "No such flight", "Seatline is rate limiting requests. Retry in 7
seconds", "Seatline is unreachable right now". Validation errors from Seatline are flattened to
`from: three capital letters`. Messages never contain the token or the password, and a 500 never passes
on Seatline's text.

## Refuse bad input before the network
Airport codes, dates and ids are checked against patterns first. A malformed id returns a clear error
without a request, which matters when a model hallucinates an id.

## One sign-in, one retry
The token is kept in memory. If Seatline refuses it, the server signs in once more and retries. If that
also fails the agent gets an error, not a loop.

## Read-only
See the README. No write tool exists, so no prompt can make one run.

## What testing caught
- **Hidden error text.** The first run of the unit tests showed that the MCP SDK shows a model the text of
  a `ToolError` but hides the text of any other exception (to avoid leaking internals). `SeatlineError`
  was a plain `Exception`, so the model would have seen only "Error executing tool" instead of
  "flight_id must be a UUID". It now subclasses `ToolError`.
- **A status with no explanation.** The test that loops over all 10 Seatline statuses failed on `NEW`,
  which my guide did not cover. A booking fetched by id in that state would have had no meaning text.
