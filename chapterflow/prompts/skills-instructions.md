Skills are instructions for specific tasks, stored as SKILL.md files.

## How to use skills
- The catalog lists skill metadata. Read a matching skill's SKILL.md at its listed location
  with {{context_read_tool}} before following its instructions.
- Load skills only when the current task matches their descriptions.
- Requirements are declared metadata; check actual runtime availability in the sandbox.
- To run a referenced skill script, read its registered text and explicitly write it into /workspace first.
- Workspace skills live in {{workspace_skills}}/<skill-name>/SKILL.md.
