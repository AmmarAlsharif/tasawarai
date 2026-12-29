# Agent Access

**Created**: 2026-12-30
**Status**: Draft
**Input**: User description: "Let users connect their AI agents (Claude Code, Codex and similar) to Tasawar AI over MCP, to read all their brands, create and rename brands, edit Brand Kits, and, once the user allows spending, generate images."

## Overview

Users increasingly work through AI agents such as Claude Code and Codex. Today those agents can't see a user's Brands or make images for them. This feature lets a user connect an Agent by adding one address and signing in with their existing account. The Agent can then work with their Brands and, once the user allows it, generate images.

Generating spends money on the user's own Provider account, so the user stays in control: spending is off for every new Agent, limits cap how much Agents can generate, and disconnecting takes effect on the Agent's next request.

Terms follow [GLOSSARY.md](../GLOSSARY.md). The main trade-offs are recorded in [ADR 0001](adr/0001-agent-access-controlled-in-app.md), [ADR 0002](adr/0002-generations-run-in-process.md) and [ADR 0003](adr/0003-agents-cannot-manage-keys-or-delete.md).

## Clarifications

### Session 2026-12-30

- Q: Which Agents must work? → A: Claude Code and Codex first. The design must also suit the hosted Claude and ChatGPT apps, which are verified once there is a permanent domain. Any Agent supporting the current registration method (CIMD) may connect; the older method (DCR) is off.
- Q: What can Agents do? → A: Read Brands, Brand Kits and Generations; create and rename Brands; edit Brand Kits; and generate images with Spending Permission.
- Q: Can Agents handle Provider Keys or delete things? → A: Never.
- Q: Does an Agent reach all of a user's Brands? → A: Yes, and every Brand action must name its Brand.
- Q: How does an Agent wait for an image? → A: It starts the Generation, receives an identifier at once, and checks back for the result.
- Q: What are the Agent Limits? → A: 3 at once and 50 per rolling 24 hours, per user, across all Agents and Brands. Failed Generations count.
- Q: What does an Agent get when an image is ready? → A: A small preview it can see, plus a link to the full image. Links stay public, as they are today.
- Q: How does disconnecting work? → A: It blocks the Agent from its next request. Only the user can undo it, with "Allow again" in the web app. Signing in again from the Agent is not enough.
- Q: Can a new Agent spend straight away? → A: No. The user turns on "Can generate images" once per Agent.
- Q: How are double charges avoided? → A: Every generation request carries an identifier chosen by the Agent. Repeating it returns the original Generation.
- Q: Which tools are offered? → A: `list_brands`, `get_brand`, `list_generation_options`, `list_generations`, `get_generation`, `create_brand`, `rename_brand`, `update_brand_kit` and `generate_image`.

## User Scenarios & Testing

### User Story 1 - Connect an Agent and Read Brands (Priority: P1)

A user opens their Account page, copies the setup command for their Agent, and signs in through the browser. Their Agent can now list their Brands and read each Brand Kit, so it can write on-brand text and prompts without the user pasting anything.

**Why this priority**: Nothing else works without a connection, and reading Brands is useful on its own.

**Independent Test**: Connect Claude Code and Codex with the commands on the Account page, ask each to describe a Brand, and compare the answer with the web app.

**Acceptance Scenarios**:

1. **Given** a signed-in user on the Account page, **When** they follow the setup steps for Claude Code or Codex and approve access, **Then** the Agent can list exactly the Brands that user owns.
2. **Given** a connected Agent, **When** it reads a Brand, **Then** it receives the Brand's name, logo link if any, Brand Kit answers and Brand Kit status.
3. **Given** a connected Agent, **When** it names a Brand owned by someone else, **Then** it gets the same "not found" answer as for a Brand that doesn't exist.
4. **Given** an Agent that is not signed in, **When** it tries to use any tool, **Then** no user data is returned and it is directed to sign in.

---

### User Story 2 - See and Disconnect Agents (Priority: P1)

A user sees every Agent they have connected and can cut one off at once. If they change their mind, they allow it again from the same place.

**Why this priority**: Users must be able to withdraw access before any Agent can change data or spend money.

**Independent Test**: Connect an Agent, disconnect it on the Account page, and confirm its next request fails, including after signing in again. Then choose "Allow again" and confirm it works.

**Acceptance Scenarios**:

1. **Given** connected Agents, **When** the user opens the Account page, **Then** each is listed with its name, when it was last used, and whether it can generate images.
2. **Given** a connected Agent, **When** the user disconnects it, **Then** its next request is refused.
3. **Given** a disconnected Agent, **When** it signs in again, **Then** it is still refused and told that the user must allow it again in the web app.
4. **Given** a disconnected Agent, **When** the user chooses "Allow again", **Then** it can read and edit Brands, but its Spending Permission is off.
5. **Given** two Agents, **When** the user disconnects one, **Then** the other keeps working.

---

### User Story 3 - Generate Images Through an Agent (Priority: P1)

The user allows an Agent to generate images. They ask it for a post, and it creates one using the Brand Kit, looks at the preview, and gives the user a link to the full image.

**Why this priority**: Making images is the main reason to connect an Agent.

**Independent Test**: Turn on Spending Permission, ask an Agent for an Instagram post, and confirm the image arrives, matches the chosen Platform Preset, and appears in web History.

**Acceptance Scenarios**:

1. **Given** an Agent without Spending Permission, **When** it asks for an image, **Then** nothing is generated or charged, and it receives a link to the page where the user can allow it.
2. **Given** an Agent with Spending Permission and a Brand with an active Provider Key, **When** it asks for an image, **Then** it promptly receives an identifier it can use to check progress.
3. **Given** a finished Generation, **When** the Agent checks it, **Then** it receives a small preview and a link to the full image.
4. **Given** a Brand with no active Provider Key for the chosen Provider, **When** the Agent asks for an image, **Then** nothing is generated, and it receives a link to that Brand's Keys page.
5. **Given** the Agent loses its connection after starting a Generation, **When** it reconnects, **Then** it can still find that Generation and its result.
6. **Given** a Generation the Agent already requested, **When** it repeats the same request identifier, **Then** it receives the original Generation and no second charge occurs.

---

### User Story 4 - Stay Within Agent Limits (Priority: P2)

A looping or misbehaving Agent can't run up a large bill, because Agent Limits stop it.

**Why this priority**: Limits protect the user's money, but the feature can be shown working without them. They must be in place before release.

**Independent Test**: Using a simulated Provider, start more Generations than each limit allows and confirm the extra ones are refused.

**Acceptance Scenarios**:

1. **Given** 3 unfinished Generations started by the user's Agents, **When** any of their Agents asks for another, **Then** it is refused and told to wait for one to finish.
2. **Given** 50 Generations started by the user's Agents in the past 24 hours, **When** an Agent asks for another, **Then** it is refused and told when it can try again.
3. **Given** the user has reached either Agent Limit, **When** they generate in the web app, **Then** it works as normal.
4. **Given** requests sent at the same moment by several Agents, **When** they would together exceed a limit, **Then** only the number allowed go ahead.

---

### User Story 5 - Set Up Brands Through an Agent (Priority: P2)

A user asks their Agent to create a Brand and fill in its Brand Kit, for example from their website.

**Why this priority**: It removes the slowest part of getting started, but users can already do it in the web app.

**Independent Test**: Ask an Agent to create a Brand, rename it and complete its Brand Kit, then confirm the results in the web app.

**Acceptance Scenarios**:

1. **Given** a connected Agent, **When** it creates or renames a Brand, **Then** the change appears in the web app and follows the same naming rules.
2. **Given** a completed Brand Kit, **When** the Agent changes only the tagline, **Then** every other answer stays the same.
3. **Given** a Brand Kit change, **When** it succeeds, **Then** the Agent receives the previous and new values, so the change can be undone.
4. **Given** a name already used by another of the user's Brands, **When** the Agent tries to use it, **Then** nothing changes and it is told why.

---

### User Story 6 - Tell Agent Images Apart (Priority: P3)

A user looking through History can see which Generations came from an Agent.

**Why this priority**: It helps users understand their activity and bill, but nothing depends on the label itself.

**Independent Test**: Generate one image in the web app and one through an Agent, then compare them in History.

**Acceptance Scenarios**:

1. **Given** a Generation started by an Agent, **When** the user views History, **Then** it carries a "via agent" label with the Agent's name when known.
2. **Given** a Generation started in the web app, or made before this feature, **When** the user views History, **Then** it has no Agent label.

### Edge Cases

- **Restart during a Generation**: a Generation still unfinished after 5 minutes is marked failed. The Agent is told the user may have been charged and should ask before trying again. It is never retried automatically.
- **Late result**: if a result arrives after a Generation was marked failed, the Generation stays failed.
- **Disconnected during a Generation**: work already under way finishes and appears in History, but the disconnected Agent can't read it.
- **Spending Permission turned off during a Generation**: work under way finishes, and new requests are refused.
- **Same request identifier, different details**: refused with an explanation, and nothing is generated.
- **Incomplete Brand Kit**: generation works as in the web app, without Brand Kit guidance, and the Agent is told the Brand Kit isn't being used.
- **Brand without a logo**: Logo Modes that need a logo are refused before anything is charged.
- **Brand deleted in the web app during a Generation**: the result is discarded, and the Agent gets "not found".
- **Sign-in service unavailable**: Agent requests are refused with a temporary error, and no access is granted.
- **Admin users**: an admin's Agent gets only that person's own Brands and no admin features.

## Requirements

### Functional Requirements

**Connecting**

- **FR-001**: Users MUST be able to connect an Agent by adding one address and signing in with their existing account, with nothing to install from Tasawar AI and no secret to copy.
- **FR-002**: Users MUST see a consent screen before an Agent gains access.
- **FR-003**: The system MUST accept only sign-ins issued for this service, and MUST refuse web app sessions used in their place.
- **FR-004**: The Account page MUST show the address and setup commands for Claude Code and Codex.
- **FR-005**: Existing web sign-in MUST keep working unchanged.

**Controlling Agents**

- **FR-006**: The Account page MUST list the user's Agent Connections with name, last use, Spending Permission and whether each is disconnected.
- **FR-007**: Disconnecting MUST take effect on the Agent's next request, and signing in again MUST NOT restore access.
- **FR-008**: Only the user, in the web app, MUST be able to allow a disconnected Agent again. Its Spending Permission MUST then be off.
- **FR-009**: Spending Permission MUST be off for every new Agent Connection, and only the user, in the web app, MUST be able to change it.
- **FR-010**: One user's choices MUST NOT affect another user of the same Agent.

**Working with Brands**

- **FR-011**: Agents MUST be able to list the user's Brands and read each one's Brand Kit.
- **FR-012**: Agents MUST be able to create and rename Brands under the same rules as the web app.
- **FR-013**: Agents MUST be able to change individual Brand Kit answers without affecting the others, and MUST receive the previous values.
- **FR-014**: Every action on a Brand MUST name that Brand. There MUST be no remembered "current Brand".
- **FR-015**: A Brand the user doesn't own MUST be indistinguishable from one that doesn't exist.

**Generating**

- **FR-016**: Agents MUST be able to see a Brand's generation options: Providers with an active Provider Key, Platform Presets with sizes, Logo Modes available, and anything that currently prevents generating.
- **FR-017**: With Spending Permission, Agents MUST be able to start a Generation using a prompt, Provider, Platform Preset and Logo Mode. The Brand Kit MUST apply as it does in the web app.
- **FR-018**: Starting a Generation MUST return an identifier without waiting for the image, and the work MUST continue if the Agent disconnects from the network.
- **FR-019**: Agents MUST be able to check any of the user's Generations, including unfinished ones, and list a Brand's past Generations.
- **FR-020**: A finished Generation MUST give the Agent a small preview and a link to the full image.
- **FR-021**: Every generation request MUST include an identifier chosen by the Agent. Repeating it with the same details MUST return the original Generation, even if both requests arrive together. Repeating it with different details MUST be refused.
- **FR-022**: Any Generation unfinished after 5 minutes MUST be marked failed, with a warning that the user may have been charged, and MUST NOT be retried automatically.
- **FR-023**: Requests that can't succeed MUST be refused before anything is charged, with a reason and, where the user can fix it, a link to the right page.

**Limits and records**

- **FR-024**: The system MUST limit each user's Agents to 3 unfinished Generations at once and 50 started per rolling 24 hours, across all Agents and Brands. Failed Generations count.
- **FR-025**: The operator MUST be able to change both Agent Limits without a code change.
- **FR-026**: Agent Limits MUST hold when requests arrive together, and MUST NOT apply to the web app.
- **FR-027**: The system MUST record each Generation Source and, for Agents, which Agent Connection started it. Existing Generations MUST count as web.
- **FR-028**: History MUST label Generations started by an Agent.

**Boundaries and release**

- **FR-029**: Agents MUST NOT be able to view, add, activate or delete Provider Keys, delete Brands, Generations or logos, upload logos, or use admin features.
- **FR-030**: Records and logs MUST NOT contain Agent sign-in tokens or Provider Keys.
- **FR-031**: The operator MUST be able to turn the feature on or off. It MUST be off by default, and while off, neither the address nor the Account section is available.
- **FR-032**: Generating in the web app MUST behave as it does today, apart from the 5-minute rule in FR-022.

### Key Entities

- **Agent Connection**: a user's authorization of one Agent. Holds the Agent's name, first and last use, Spending Permission and whether it is disconnected. Belongs to one user.
- **Generation** (extended): also records its Generation Source, the Agent Connection that started it and the Agent's request identifier, when there is one.
- **Brand**, **Brand Kit** and **Provider Key**: existing and unchanged.

## Success Criteria

### Measurable Outcomes

- **SC-001**: A user with an account can connect Claude Code or Codex and see their Brands in under 3 minutes, using only the Account page instructions.
- **SC-002**: Agents receive a Generation identifier within 5 seconds in 95% of valid requests.
- **SC-003**: In testing, 100% of requests from a disconnected Agent are refused, starting with the first one after disconnecting.
- **SC-004**: In testing, repeated and simultaneous requests with the same identifier never cause more than one paid request.
- **SC-005**: In testing, Agent Limits are never exceeded, including when many requests arrive together.
- **SC-006**: No test finds a way for an Agent to reach another user's data, a Provider Key, a deletion or an admin feature.
- **SC-007**: Every Generation reaches a final state within 6 minutes of starting, including when the service restarts.
- **SC-008**: Claude Code and Codex each complete the full pass: connect, read, edit, generate, hit a limit, disconnect, allow again, and recover from a restart.

## Assumptions

These fill gaps not covered in the design discussion:

- An Agent is recognized by its app, not by device, so the same app on two computers may appear as one Agent Connection.
- A disconnected Agent stays in the list so the user can allow it again.
- Generations the user deletes in the web app no longer count toward the daily limit. Agents can't delete, so they can't use this to get around it.
- A request identifier protects against repeats for as long as its Generation exists.
- The 5-minute rule covers web Generations too, so one interrupted by a restart shows as failed rather than staying unfinished.
- Agents ask for their own confirmation before using tools where they support it. Tasawar AI adds no confirmation per image.

## Dependencies

- The sign-in service must support the current registration method, sign-ins that can be checked on every request, and marking each sign-in for this service.
- A permanent domain is needed before production release and before testing the hosted Claude and ChatGPT apps. Development and testing with Claude Code and Codex can go ahead locally.
- OpenAI retires the image model used today on 10 February 2027. Replacing it is separate work, but OpenAI Generations from Agents depend on it after that date.

## Out of Scope

- Logo upload, deletion, Provider Key management and admin features through Agents
- Editing or making variations of existing images
- Private or expiring image links
- Choosing which Brands each Agent can reach
- Generations that survive a restart
- Setup instructions for the hosted Claude and ChatGPT apps, until there is a permanent domain
