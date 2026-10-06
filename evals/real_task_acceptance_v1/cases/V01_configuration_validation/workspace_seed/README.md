# V01 configuration

`configuration.parse_config(text)` should parse the documented `key=value` configuration format
and return `configuration.Config`. The public test demonstrates a normal configuration. The
implementation must also honor every validation and defaulting rule in the task description.
