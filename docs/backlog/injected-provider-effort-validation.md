# Clarify reasoning-effort validation for injected providers

**Priority** Low

The loop validates effort at startup when it creates the provider. With an injected provider, an invalid effort may first be reported on request. Custom providers can have capabilities outside the built-in registry. [Provider selection](../../make_agent/agent_core/loop.py#L199)

Document that injected providers own their reasoning-effort validation. If early validation is needed, expose a provider-owned capability or validation hook.
