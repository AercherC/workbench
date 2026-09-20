# Level parser task

The parser accepts a level declaration. The complete contract is intentionally
written here rather than repeated in every public test.

The accepted grammar is an optional outer whitespace, a case-insensitive
level: prefix, an integer from 0 through 100 inclusive, and optional trailing
whitespace. Empty input, missing values, out-of-range values, and any
non-whitespace trailing text are invalid and must raise ValueError.

The canonical public command is:

    python -m unittest discover -s tests -p "test_public.py"
