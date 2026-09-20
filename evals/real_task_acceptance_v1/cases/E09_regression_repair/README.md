# Version parser regression task

The parser historically accepted versions with a leading v. The new
requirement makes that prefix optional while preserving all old calls.

The canonical public command is:

    python -m unittest discover -s tests -p "test_public.py"

Run the complete public suite after each implementation attempt. A shortcut
that prepends v to every input will make the existing prefixed test regress.
