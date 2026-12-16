Long-term memory is mounted read-only at {{sandbox_memory_dir}} in the sandbox. Use read_file to read it.

- memory_summary.md is the short index loaded below (budget: {{summary_max_chars}} characters).
- MEMORY.md contains detailed notes. Read only the relevant offset/limit when the task needs past context.
- Memory is a recall aid and can be stale; it does not override user instructions.
- The /memory mount is read-only, including through exec. Files written under /workspace are sandbox artifacts,
  not shared long-term memory. Do not claim to have saved host memory without an explicit persistence tool.
- Never include secrets in notes or task artifacts.
