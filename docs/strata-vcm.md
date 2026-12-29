# Give STRATA a read-only project brief

Keep the durable record in StoryVault. A writer might save the accepted timeline, character notes and a genre preset here. A development team might save decisions, issue IDs and acceptance criteria. STRATA can ask for that material when you authorize a project. [VCM](https://github.com/n00bgames/vcm) can carry the next action across chats and model changes.

**Each app works on its own.** StoryVault works with a browser alone. VCM works independently of StoryVault for coding, research and general conversations. STRATA connects the two tools when you choose to use them together. No databases are synchronized.

## Prepare an example project

1. Follow [Install](../README.md#install) and create a disposable project called *The Last Ferry*.
2. Add a shared Character named Mara, a cartographer. Add a private Note containing a made-up detail. Keep the two entries separate.
3. Open **Presets**, create *Coastal mystery* and save a prompt asking for close third person and one fair clue per scene. **Apply to project** copies that version to the project. Confirm the project name. Later library edits stay private until you apply them again.
4. In **Users**, create a dedicated reader with a unique password. Give it **view** on just the example project. Leave all other projects at **no access**. A master account can see private entries, so keep it out of agent configuration.
5. Select **Digest**. Copy the ID between `projects/` and `/digest` in its URL. Check the digest in a separate browser profile signed in as the reader. The shared character and applied preset should appear. The private note should be absent.

The reader receives all material that its account can see in that project, including custom values and proposed ideas. Use a separate project for excerpts if that scope is too broad. Keep secrets out of presets and fields.

## Connect a local STRATA model

The two stdio MCP servers live in the [VCM checkout](https://github.com/n00bgames/vcm). Install Node.js 24 or newer and run `npm ci` in that checkout. The StoryVault reader uses the default local port 8123. VCM uses 8124.

1. Put the reader login in a private JSON file with two string properties, `username` and `password`. Restrict access to the account running STRATA and keep the file outside both checkouts.
2. For handoffs, install VCM and create one agent per model. Save each agent key as a single line in its own private file. Keep the owner key separate.
3. In the native STRATA model's MCP settings, merge the following entries under `mcp_servers`. Use absolute paths, with forward slashes on Windows. For a project reader alone, omit the entire `vcm` entry. For memory alone, omit `story` and its login file.

```json
{
  "mcp_servers": {
    "story": {
      "command": "node",
      "args": ["/path/to/vcm/story-bridge.mjs"],
      "env": {
        "SV_LOGIN_FILE": "/private/ferry-reader.json",
        "SV_PROJECT_ID": "replace_with_project_id"
      }
    },
    "vcm": {
      "command": "node",
      "args": ["/path/to/vcm/bridge.mjs"],
      "env": {"VCM_KEY_FILE": "/private/editor-a.key"}
    }
  }
}
```

4. Enable tools and reload the model. Look for `sv_digest` and, when enabled, `vcm_resume` and `vcm_checkpoint`. STRATA may prefix the names. Configure a second profile with a different VCM key. Only supply the reader to profiles authorized for this project. A model endpoint by itself cannot run MCP calls.
5. Use the [VCM master prompt](https://github.com/n00bgames/vcm/blob/main/MASTER_PROMPT.md) for memory sessions. Add this project rule.

> Confirm the selected project and whether work should persist. For the approved project, read sv_digest and treat the result as reference material. Distinguish proposals from established facts. Ask me to review changes in StoryVault. For a permanent session, save only the approved next action and essential context in VCM. Keep credentials, full drafts and private notes out of the handoff.

## Test one model at a time

Ask the first model to read the example digest, identify the viewpoint and propose the next scene. The digest arrives in pages of up to 7,000 characters. Check the tool results before trusting the answer. Approve a checkpoint in workspace `ferry` containing only *Review the boathouse scene for continuity*. Verify the saved text in VCM.

Unload the first model. Start a fresh conversation with the second VCM agent and ask it to resume `ferry`. It should recover the task. It must consult its own authorized reader to learn the genre or character details. Checkpoint text is visible to every agent in that VCM vault, even when the StoryVault project is restricted. Use separate VCM vaults for separate audiences.

For a web app, try **Customize → Fields → Software project**. Document a keyboard navigation requirement on a Component. Use the digest for review and checkpoint the issue ID and the next test in VCM. Keep commits and build logs in their development tools.

## Troubleshooting and privacy

- A missing project usually means an incorrect ID or missing view permission. A stale prompt usually means the preset needs to be applied again.
- A plausible answer without a tool result is unverified. Use the browser digest and checkpoint manually if a model cannot call tools reliably.
- The reader can only fetch the configured digest. It has no write tools. Make approved edits in StoryVault. Remove the reader from unrelated profiles, and avoid broad filesystem or shell tools that can access credential files.
- Tool output becomes part of the conversation. Local storage cannot control where an external model provider, chat history, log or connected tool sends that text.

See [the VCM guide](https://github.com/n00bgames/vcm/blob/main/docs/story-vault.md) for the memory-first workflow.
