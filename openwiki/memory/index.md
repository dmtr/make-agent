# Files

- [Conversation memory](conversation-memory.md) - The SQLite + FTS5 persistent store at ~/.make-agent/<slug>/makefile/memory.db — schema, message persistence per turn, sanitized keyword search, checkpoint storage, and the memory tools exposed to the model.
- [Session preferences](session-preferences.md) - How make-agent persists startup parameters per launch in memory.db's sessions table and recalls them on the next launch — last-session defaults and the per-model reasoning-effort resolution chain.
