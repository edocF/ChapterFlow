Skills are instructions for specific tasks, stored as SKILL.md files.

## How to use skills
- The catalog lists skill metadata. Read a matching skill's SKILL.md at its listed location
  with read_file before following its instructions.
- Load skills only when the current task matches their descriptions.
- Requirements are declared metadata; check actual runtime availability in the sandbox.
- Skills are mounted read-only at {{sandbox_skills_dir}}/<skill-name>/SKILL.md, including their supporting files.
- Workspace skills override builtin skills with the same name. The catalog points to the selected version.
- Run scripts from their mounted paths with exec when appropriate. Save outputs in /workspace or /tmp.
