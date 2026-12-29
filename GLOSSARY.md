# Tasawar AI

Tasawar AI lets people create on-brand social media images using their own AI provider accounts.

## Language

**User**:
A person with a Tasawar AI account, who owns zero or more **Brands**.
_Avoid_: Customer, member, client

**Brand**:
An identity a **User** creates images for, with a name and an optional logo. It belongs to exactly one **User**.
_Avoid_: Project, workspace, client

**Brand Kit**:
The answers describing how a **Brand** looks and speaks: tagline, tone, audience, colors and words to avoid.
_Avoid_: Brand profile, style guide, brand settings

**Provider**:
An outside AI service that makes the images, such as OpenAI or Gemini.
_Avoid_: Model, vendor, engine

**Provider Key**:
A **User**'s own credential for a **Provider**, stored on one **Brand**. **Generations** are billed to it.
_Avoid_: API key, token, secret

**Generation**:
One request to make one image for a **Brand**, together with its outcome. It exists from the moment it is requested, so it may be unfinished or failed.
_Avoid_: Image (that is only the result), job, render

**Platform Preset**:
A named social media format, such as Instagram Story, that fixes the size of a **Generation**.
_Avoid_: Size, template, format

**Logo Mode**:
How a **Brand**'s logo is used in a **Generation**: not at all, requested in the prompt, stamped on afterwards, or both.
_Avoid_: Watermark setting

**Agent**:
AI software outside Tasawar AI, such as Claude or Codex, that a **User** has allowed to act on their behalf.
_Avoid_: Bot, assistant, integration, MCP client

**Agent Connection**:
A **User**'s authorization of one **Agent**, covering all their **Brands**. The **User** can disconnect it, and only the **User** can allow it again.
_Avoid_: Integration, session, grant

**Spending Permission**:
The **User**'s approval, given per **Agent Connection** and off at first, for that **Agent** to start **Generations**.
_Avoid_: Write access, scope

**Agent Limit**:
The cap on how many **Generations** a **User**'s **Agents** may start, both at once and per day, across all their **Brands**.
_Avoid_: Quota, credits, allowance

**Generation Source**:
Where a **Generation** was requested from: the web app or an **Agent**.
_Avoid_: Origin, channel
