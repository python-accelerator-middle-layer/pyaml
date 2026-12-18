# pyAML

**Python Accelerator Middle Layer — Core Package**

[![Documentation Status](https://readthedocs.org/projects/pyaml/badge/?version=stable)](https://pyaml.readthedocs.io/en/stable/?badge=stable)
[![Latest stable release](https://img.shields.io/pypi/v/accelerator-middle-layer.svg)](https://pypi.org/project/accelerator-middle-layer/)

## Overview

Python Accelerator Middle Layer (pyAML) is a joint technology platform for design, commissioning and operation of particle accelerators.

The pyAML core package provides a control-system-independent framework for representing and interacting with particle accelerators. It is designed to work with separate packages implementing control-system-specific interfaces, allowing accelerator models and applications to be used with different control systems.

For more information about the overall project, visit the [Python Accelerator Middle Layer homepage](https://python-accelerator-middle-layer.github.io/).

## Installation

Install from PyPI:

```bash
pip install accelerator-middle-layer
```

## Configuration resolvers

All registered resolvers use `$resolver(payload)`. Spaces around the payload
are optional:

```yaml
host: $env( TANGO_HOST )
lattice: $path( lattices/ring.mat )
device: $template( device,Q1 )
```

Scalar results can also be interpolated in strings, for example
`"http://$env(HOST):$env(PORT)"`. Expressions occupying the entire value retain
the resolver's result type, including dictionaries and lists.

Parentheses in resolver payloads and surrounding text must be balanced:

```yaml
lattice: $path(data/run(1).mat)
```

Unmatched parentheses raise an error before resolution. Filenames with unmatched
literal parentheses are unsupported; there is no quoting or escaping mechanism.

Use `$include(filename)` to include YAML or JSON configuration fragments:

```yaml
arrays: $include( arrays.yaml )
devices: $include( devices.yaml )
```

Spaces around the filename are optional. This syntax works in local and HTTP(S)
configurations, and included lists are flattened when used as list entries.
In JSON, write the expression as a string: `"devices": "$include( devices.json )"`.

The former `${resolver:payload}` syntax is no longer supported; update existing
configurations to `$resolver(payload)`.

## Development

To contribute to pyAML, clone the repository and install it with the development and testing dependencies:

```bash
git clone https://github.com/python-accelerator-middle-layer/pyaml.git
cd pyaml
pip install -e ".[dev,test]"
```

Run the tests:

```bash
pytest
```

Install the pre-commit hooks:

```bash
pre-commit install
```

## Contributing

Contributions are very welcome. Please report issues or suggest improvements through the [GitHub issue tracker](https://github.com/python-accelerator-middle-layer/pyaml/issues), or submit a pull request. To submit a pull request, please first request membership in the project.
