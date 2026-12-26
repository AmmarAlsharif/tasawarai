---
name: open-pr
description: Open a pull request on GitHub for the Tasawarai project
disable-model-invocation: true
---

Open a pull request for the work in this checkout.
1. The work is everything uncommitted in the checkout, whoever made it. Stop only if there is nothing uncommitted and nothing ahead of `origin/master`. If the branch is `master`, make a new branch named for the change.
2. Run `make lint`, then `make test`. If either fails, stop and show the failure. Leave the fix and the PR to the user.
3. Commit what is uncommitted, with one plain sentence that says what changed.
4. Push the branch to `origin`.
5. Open the PR against `master` with `gh pr create`. The title is the commit sentence.
   The body has three short parts:
   - **What changed**: two or three lines for someone who has not read the conversation.
   - **How it was checked**: the commands from step 2 and the result of each, such as the number of tests passed. Add any check done by hand, and say so if the change was not tried in the running app.
   - **What it cannot do yet**: the gaps you know of, or "No known gaps." if there are none.
6. Print the PR's URL. Merging is the user's.
