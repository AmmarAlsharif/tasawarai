# Agent access and spending are controlled in our app, not by Clerk alone

Clerk signs users in and issues agent tokens, but we keep our own record of each Agent Connection and check it on every request. The app owns disconnecting, "Allow again" and the Spending Permission, which starts off. We found no Clerk API that lists or cancels a user's agent sign-ins without holding a token, and published tests by another project showed an agent getting write permission despite read-only defaults, so Clerk's consent screen can't be the only guard on the user's money.

## Considered Options

- **Clerk scopes and consent only.** Less to build, but users could not see or cut off their agents from our app.
- **Letting a fresh sign-in restore a disconnected agent.** Rejected because we can't reliably tell a new sign-in from a token issued before the disconnect. Only the user, in the web app, can allow it again.

## Consequences

- Agent tokens are opaque and are checked with Clerk on each request, so agents stop working if Clerk is down.
- The same agent app on two computers may count as one Agent Connection.
