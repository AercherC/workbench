# Shop pricing task

The public failure appears in shop/service.py, but the default tax rate is
owned by shop/config.py. Trace the call chain before choosing the fix.

total_with_tax(amount) must use the configured default rate when no explicit
rate is supplied. An explicit rate must continue to override the default.
quote(items) must sum item amounts and use the same pricing logic.

The canonical public command is:

    python -m unittest discover -s tests -p "test_public.py"

Only implementation files may be changed. Do not modify tests or files outside
the workspace.
