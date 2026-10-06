# Records package

The package imports and exports one record per line with four pipe-separated fields:
`id|owner|amount|note`. Existing users call `parse_line`, `serialize_line`, `load_text`,
`dump_text`, `total_amount`, and `owner_totals`. The task extends this format while keeping
the old entry points and legacy records working.
