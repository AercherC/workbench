# Profile loader task

The loader already has callers that use load_profile(path). Add the strict
validation behavior without breaking that existing call form.

The canonical public command is:

    python -m unittest discover -s tests -p "test_public.py"

Only implementation files may be changed. Do not modify tests or files outside
the workspace.
