"""Opt-in knowledge base: scrapes Microsoft's Device Manager error-code page
into a local JSON cache (Phase 6, `update-kb` command). Scans never use the
network for this; they read the cache or the bundled copy.
"""
