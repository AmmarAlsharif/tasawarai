# Generations run in the backend process, not a durable queue

An image can take longer than agents will wait on one call, so agent Generations start in the background and the agent checks back for the result. We run that work inside the backend process instead of adding a durable job queue, which is a lot of machinery for a rare failure.

## Consequences

- A restart or deploy can lose a Generation that is under way, even though the Provider may have charged for it. One still unfinished after 5 minutes is marked failed, with a warning that the User may have been charged. It is never retried automatically.
- Generation status and Agent Limits must live in the database, because the host can run several copies of the app.
