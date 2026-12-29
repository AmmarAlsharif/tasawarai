# Agents can never manage Provider Keys or delete anything

Agents can read and change Brands, but Provider Keys and every kind of deletion stay in the web app. A key given to an agent would end up in chat transcripts and the agent vendor's logs. Deleting a Brand also destroys its images and keys, which is too much to leave to an agent's misunderstanding.

## Consequences

When an agent needs a key that isn't there, it gets a link to the Brand's Keys page to pass to the User. Agents may see which Providers have an active key, but never the key or its hint.
