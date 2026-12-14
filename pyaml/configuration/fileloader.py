"""
Load PyAML configuration files and expand nested references.

The loader supports YAML and JSON files, parameterized templates, environment
and path resolvers, recursive file includes, and optional source-location
metadata for diagnostics.
"""

import io
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Hashable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Union

import yaml
from yaml import CLoader
from yaml.constructor import ConstructorError
from yaml.loader import SafeLoader

from .. import PyAMLException
from .template import TemplateManager

logger = logging.getLogger(__name__)


LOCATION_KEY = "__location__"
FIELD_LOCATIONS_KEY = "__fieldlocations__"
RESOLVER_PATTERN = re.compile(r"\$\{([^{}]+)\}|\$include\(([^()]*)\)")


def _resolver_expression(match: re.Match[str]) -> str:
    """Normalize either resolver syntax to a registry expression."""
    if match.group(1) is not None:
        return match.group(1).strip()
    return f"include:{match.group(2).strip()}"


def include_reference(value: Any) -> str | None:
    """Return the path from a full include expression, or None."""
    if not isinstance(value, str) or (match := RESOLVER_PATTERN.fullmatch(value)) is None:
        return None
    prefix, separator, payload = _resolver_expression(match).partition(":")
    if separator and prefix.strip() == "include":
        return payload.strip()
    return None


class RootFolder:
    """
    Manage the base directory for relative configuration paths.

    Parameters
    ----------
    path : str or pathlib.Path or None, optional
        Directory used to resolve relative paths.

    Methods
    -------
    set(path)
        Set the directory used to resolve relative configuration files.
    get()
        Return the resolved configuration root directory.
    expand_path(path)
        Resolve a configuration path against the root directory.
    """

    def __init__(self, path: str | Path | None = None):
        """
        Initialize the configuration path root.

        If ``path`` is omitted, the current working directory is used.
        """
        if path is None:
            self._path = Path.cwd().resolve()
        else:
            self._path = Path(path).resolve()

    def set(self, path: str | Path) -> None:
        """
        Set the directory used to resolve relative configuration files.

        Parameters
        ----------
        path : str or pathlib.Path
            New configuration root directory.
        """
        self._path = Path(path).resolve()

    def get(self) -> Path:
        """Return the resolved configuration root directory."""
        return self._path

    def expand_path(self, path: str | Path) -> Path:
        """
        Resolve a configuration path against the root directory.

        Relative paths are interpreted relative to the configured root folder.

        Parameters
        ----------
        path : str or pathlib.Path
            Path to resolve.

        Returns
        -------
        pathlib.Path
            Absolute, normalized path.
        """

        path = Path(path)
        if not path.is_absolute():
            path = self._path / path
        return path.resolve()


ROOT = RootFolder()


class PyAMLConfigCyclingException(PyAMLException):
    """
    Raised when a configuration file includes itself through a cycle.

    Parameters
    ----------
    error_filename : str
        File that triggered the cycle.
    path_stack : list[pathlib.Path]
        Include chain leading to the cycle.
    """

    def __init__(self, error_filename: str, path_stack: list[Path]):
        """
        Initialize an exception describing a circular file include.
        """

        self.error_filename = error_filename

        parent_file_stack = [parent_path.name for parent_path in path_stack]
        super().__init__(f"Circular file inclusion of {error_filename}. File list before reaching it: {parent_file_stack}")


@dataclass
class LoadContext:
    """
    Track include state during one recursive loading session.

    Parameters
    ----------
    include_locations : bool, optional
        Preserve source locations in loaded mappings.
    include_stack : list[pathlib.Path], optional
        Active include chain. Usually left empty for a new session.
    expand : callable or None, optional
        Callback used to expand generated configurations. Installed temporarily
        by the active file loader and restored when that loader finishes.
    templates : TemplateManager, optional
        Template registry shared by files in this session. Defaults to a fresh registry.

    Methods
    -------
    loading(path)
        Temporarily add a file to the active include chain.
    """

    include_locations: bool = False
    include_stack: list[Path] = field(default_factory=list)
    expand: Callable[[Any], Any] | None = None
    # Is populated with ConfigLoader's expand function for use in template resolver
    templates: TemplateManager = field(default_factory=TemplateManager)

    @contextmanager
    def loading(self, path: Path):
        """
        Temporarily add a file to the active include chain.

        Parameters
        ----------
        path : pathlib.Path
            File that is about to be loaded.

        Raises
        ------
        PyAMLConfigCyclingException
            If ``path`` is already on the active include stack.
        """

        # Check if the file is currently in the chain
        # Raise a cycling error if that is the case
        if path in self.include_stack:
            raise PyAMLConfigCyclingException(path.name, self.include_stack)

        # Add the file to the stack to record that it is now being loaded
        self.include_stack.append(path)
        try:
            # Run the code in the with block
            yield
        finally:
            # Remove the file to stack to record that it has finished loading
            self.include_stack.pop()


Resolver = Callable[[str, LoadContext | None], Any]
RESOLVERS: dict[str, Resolver] = {}


def resolver(name: str):
    """
    Register a function as a configuration value resolver.

    Args:
        name: Prefix used to invoke the resolver (for example ``"env"``
            or ``"include"``).

    Returns:
        A decorator that registers the decorated function in the global
        resolver registry.
    """

    def decorate(func: Resolver) -> Resolver:
        """
        Register ``func`` under the resolver prefix.

        Parameters
        ----------
        func : Resolver
            Resolver function accepting a payload and loading context.

        Returns
        -------
        Resolver
            The original resolver function.
        """
        RESOLVERS[name] = func
        return func

    return decorate


@resolver("env")
def resolve_env(value: str, _context: LoadContext | None = None) -> str:
    """
    Resolve an environment variable by name.

    Parameters
    ----------
    value : str
        Name of the environment variable.
    _context : LoadContext or None, optional
        Unused loading context retained for resolver compatibility.

    Returns
    -------
    str
        Environment variable value.

    Raises
    ------
    PyAMLException
        If the environment variable is not set.
    """
    try:
        return os.environ[value]
    except KeyError as exc:
        raise PyAMLException(f"Environment variable '{value}' is not set") from exc


@resolver("path")
def resolve_path(value: str, _context: LoadContext | None = None) -> str:
    """
    Resolve a configuration path without loading the file.

    Relative paths are expanded using the configured root folder.

    Parameters
    ----------
    value : str
        Path to resolve.
    _context : LoadContext or None, optional
        Unused loading context retained for resolver compatibility.

    Returns
    -------
    str
        Absolute, normalized path.
    """
    return str(ROOT.expand_path(value))


@resolver("include")
def resolve_include(value: str, context: LoadContext | None = None) -> Any:
    """
    Load and include the contents of a configuration file.

    Parameters
    ----------
    value : str
        Path to the configuration file.
    context : LoadContext, optional
        Shared loading context used to detect inclusion cycles.

    Returns
    -------
    object
        Parsed and expanded configuration data.

    Raises
    ------
    RuntimeError
        If no loading context is provided.
    """
    if context is None:
        raise RuntimeError("Include resolver requires LoadContext")
    return _load(value, context)


@resolver("template")
def resolve_template(value: str, context: LoadContext | None = None) -> Any:
    """
    Instantiate a template and recursively expand its configuration.

    Parameters
    ----------
    value : str
        Name and comma-separated string arguments in the format
        ``NAME,ARG1,ARG2,...``, or ``NAME`` for no arguments. A trailing comma
        supplies an empty-string argument. Commas in arguments are not escaped.
    context : LoadContext or None, optional
        Active loading context providing the template registry and expansion
        callback. Required for resolution despite the compatibility default.

    Returns
    -------
    object
        Parsed and expanded configuration data.

    Raises
    ------
    PyAMLException
        If the active context is missing, the template name is unknown, or
        expansion exceeds the recursion limit. Expansion errors also propagate.
    PyAMLConfigException
        If the number of arguments does not match the template parameters.
    """
    if context is None or context.expand is None:
        raise PyAMLException("Template resolver requires an active loading context.")

    try:
        name, separator, argument_text = value.partition(",")
        arguments = argument_text.split(",") if separator else []
        try:
            generated = context.templates.generate(name, *arguments)
            return context.expand(generated)
        except RecursionError as exc:
            raise PyAMLException(
                f"Recursion limit reached while expanding template {name!r}. "
                "Check for circular template references or excessive nesting."
            ) from exc
    except KeyError as exc:
        raise PyAMLException(f"Invalid template resolver call {value}.") from exc


def load(filename: str, include_locations: bool = False, *, templates: TemplateManager | None = None) -> Union[dict, list]:
    """
    Load a configuration file, register templates, and expand references.

    Parameters
    ----------
    filename : str
        YAML or JSON filename. Relative paths are resolved against ``ROOT``.
    include_locations : bool, optional
        Preserve source-location metadata in YAML mappings. Defaults to False,
        which uses the faster C-based YAML loader without location metadata.
    templates : TemplateManager or None, optional
        Registry to share across configuration fragments. If omitted, a fresh
        registry is created. Included files share the same registry.

    Returns
    -------
    dict or list
        Expanded configuration with root-level template definitions removed.

    Raises
    ------
    PyAMLException
        If the file format is unsupported, parsing fails, or reference
        expansion fails.
    PyAMLConfigException
        If template registration or argument-count validation fails.
    """

    # Create a new context
    context = LoadContext(
        include_locations=include_locations,
        templates=templates if templates is not None else TemplateManager(),
    )

    return _load(filename, context)


def _load(filename: str, context: LoadContext) -> Union[dict, list]:
    """Load a single configuration file using the appropriate parser."""

    path = ROOT.expand_path(filename)

    with context.loading(path):
        if filename.endswith((".yaml", ".yml")):
            loader = YAMLLoader(path, context)
        elif filename.endswith(".json"):
            loader = JSONLoader(path, context)
        else:
            raise PyAMLException(f"{filename} File format not supported (only .yaml .yml or .json)")

        previous_expand = context.expand
        context.expand = loader.expand
        try:
            return loader.load()
        finally:
            context.expand = previous_expand


class ConfigLoader(ABC):
    """
    Base class for parsers that expand nested configuration references.

    Parameters
    ----------
    path : pathlib.Path
        Configuration file being loaded.
    context : LoadContext
        Shared state for recursive includes and cycle detection.

    Methods
    -------
    expand(obj)
        Recursively expand configuration values.
    register_templates(config)
        Register and remove root-level template definitions before expansion.
    load()
        Load and parse the current configuration file.
    """

    def __init__(self, path: Path, context: LoadContext):
        """Store the file path and shared loading context."""

        self.path = path
        self.context = context

    def expand(self, obj: Union[dict, list, Any]) -> Union[dict, list, Any]:
        """
        Recursively expand configuration values.

        Dictionaries and lists are traversed recursively, while string values
        are resolved using the registered resolvers. All other values are
        returned unchanged.
        """

        if isinstance(obj, dict):
            return self._expand_dict(obj)
        if isinstance(obj, list):
            return self._expand_list(obj)
        if isinstance(obj, str):
            return self._expand_string(obj)
        return obj

    def _expand_string(self, value: str) -> Any:
        """
        Expand resolver expressions and file references in a string.

        If the entire string is a resolver expression (for example
        ``"${env:HOME}"`` or ``"$include( config.yaml )"``), the resolved value is
        returned directly and may be of any type.
        The legacy ``"${include:config.yaml}"`` syntax is also supported.

        Resolver expressions embedded inside a larger string are interpolated
        into the surrounding text. Only scalar values may be interpolated;
        attempting to embed a dictionary or list raises a ``PyAMLException``.

        After resolver expansion, plain strings that refer to supported
        configuration files are loaded automatically.

        Args:
            value: The string value to expand.

        Returns:
            The expanded value, which may be a string or another object if the
            input consists solely of a resolver expression.
        """

        full_match = RESOLVER_PATTERN.fullmatch(value)
        if full_match:
            return self._resolve_resolver_expression(_resolver_expression(full_match))

        # Handle embedded case
        def replace(match: re.Match[str]) -> str:
            """
            Replace one embedded resolver expression with its value.

            Parameters
            ----------
            match : re.Match[str]
                Match containing the resolver expression to expand.

            Returns
            -------
            str
                String representation of the resolved scalar value.
            """
            expression = _resolver_expression(match)
            resolved = self._resolve_resolver_expression(expression)

            if isinstance(resolved, (dict, list)):
                raise PyAMLException(
                    f"Resolver '{expression}' returned a {type(resolved).__name__}, "
                    "which cannot be interpolated into a string."
                )

            return str(resolved)

        value = RESOLVER_PATTERN.sub(replace, value)

        return value

    def _resolve_resolver_expression(self, expr: str) -> Any:
        """
        Resolve a single resolver expression.

        The expression must have the form ``"<resolver>:<payload>"``, for
        example ``"env:HOME"`` or ``"include:config.yaml"``. The resolver is
        looked up in the global resolver registry and invoked with the
        supplied payload.

        Args:
            expr: Resolver expression without the surrounding ``"${...}"``.

        Returns:
            The value returned by the matching resolver.

        Raises:
            PyAMLException: If the expression is malformed or references an
                unknown resolver.
        """
        if ":" not in expr:
            raise PyAMLException(f"Invalid resolver expression '{expr}'")

        prefix, payload = expr.split(":", 1)
        resolver = RESOLVERS.get(prefix.strip())
        if resolver is None:
            raise PyAMLException(f"Unknown resolver '{prefix.strip()}'")

        return resolver(payload.strip(), self.context)

    def _expand_dict(self, data: dict) -> dict:
        """Recursively expand dictionary values and enrich cycle errors with location information."""

        for key, value in list(data.items()):
            try:
                data[key] = self.expand(value)
            except PyAMLConfigCyclingException as exc:
                self._raise_cycle_error(exc, data, key)
        return data

    def _raise_cycle_error(self, exc: PyAMLConfigCyclingException, obj: dict, key: Any) -> None:
        """Re-raise a cycle error with file location information, if available."""

        location = obj.get(LOCATION_KEY)
        field_locations = obj.get(FIELD_LOCATIONS_KEY)

        location_str = ""
        if location:
            file, line, col = location
            if field_locations and key in field_locations:
                file, line, col = field_locations[key]
            location_str = f" in {file} at line {line}, column {col}"

        raise PyAMLException(f"Circular file inclusion of {exc.error_filename}{location_str}") from exc

    def _expand_list(self, items: list) -> list:
        """
        Recursively expand the elements of a list.

        Lists returned by an explicit include resolver are spliced into the
        current list. Other nested lists are preserved.
        """
        expanded: list[Any] = []

        for item in items:
            is_include = include_reference(item) is not None

            value = self.expand(item)

            if is_include and isinstance(value, list):
                expanded.extend(value)
            else:
                expanded.append(value)

        return expanded

    def register_templates(self, config):
        """
        Register root-level templates in the current loading context.

        Parameters
        ----------
        config : object
            Parsed configuration. For dictionaries, the ``templates`` section
            is removed in place and its definitions are registered. Other
            values are left unchanged.

        Raises
        ------
        PyAMLConfigException
            If a template name is already registered in this context's registry.
        KeyError
            If a definition lacks ``name``, ``parameters``, or ``config``.
        """
        if not isinstance(config, dict):
            return

        for template in config.pop("templates", []):
            self.context.templates.add(
                name=template["name"],
                parameters=template["parameters"],
                config=template["config"],
            )

    @abstractmethod
    def load(self) -> Union[dict, list]:
        """Load and parse the current configuration file."""
        ...


class YAMLLoader(ConfigLoader):
    """
    Load and expand YAML configuration files.

    Parameters
    ----------
    path : pathlib.Path
        Configuration file being loaded.
    context : LoadContext
        Shared state for recursive includes and cycle detection.

    Methods
    -------
    load()
        Parse YAML, register root-level templates, and expand references.
    """

    def __init__(self, path: Path, context: LoadContext):
        """Create a YAML loader for the given file."""

        super().__init__(path, context)
        self._loader = SafeLineLoader if context.include_locations else CLoader

    def load(self) -> Union[dict, list]:
        """Parse YAML, register root-level templates, and expand configuration references."""

        logger.log(logging.DEBUG, f"Loading YAML file '{self.path}'")
        with open(self.path) as file:
            try:
                parsed_config = yaml.load(file, Loader=self._loader)
                # "templates" is popped out here if it exists
                self.register_templates(parsed_config)
                return self.expand(parsed_config)
            except yaml.YAMLError as exc:
                raise PyAMLException(f"{self.path}: {exc}") from exc


class JSONLoader(ConfigLoader):
    """
    Load and expand JSON configuration files.

    Parameters
    ----------
    path : pathlib.Path
        Configuration file being loaded.
    context : LoadContext
        Shared state for recursive includes and cycle detection.

    Methods
    -------
    load()
        Parse JSON, register root-level templates, and expand references.
    """

    def __init__(self, path: Path, context: LoadContext):
        """Create a JSON loader for the given file."""

        super().__init__(path, context)

    def load(self) -> Union[dict, list]:
        """Parse JSON, register root-level templates, and expand configuration references."""

        logger.log(logging.DEBUG, f"Loading JSON file '{self.path}'")
        with open(self.path) as file:
            try:
                parsed_config = json.load(file)
                # "templates" is popped out here if it exists
                self.register_templates(parsed_config)
                return self.expand(parsed_config)
            except json.JSONDecodeError as exc:
                raise PyAMLException(f"{self.path}: {exc}") from exc


class SafeLineLoader(SafeLoader):
    """
    YAML loader that preserves line and column information for mappings.

    Parameters
    ----------
    stream : io.TextIOBase
        Stream to parse. Its ``name`` is recorded so errors can cite the source file.

    Methods
    -------
    construct_mapping(node, deep=False)
        Build a mapping and attach location metadata to it.
    """

    def __init__(self, stream):
        """Create the YAML loader and record the source filename."""

        super().__init__(stream)
        self.filename = stream.name if isinstance(stream, io.TextIOWrapper) else ""

    def construct_mapping(self, node, deep=False):
        """Build a mapping and attach location metadata to it."""

        mapping = {}
        field_mapping = {}

        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                raise ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found unhashable key",
                    key_node.start_mark,
                )

            value = self.construct_object(value_node, deep=deep)
            mapping[key] = value
            field_mapping[key] = (
                self.filename,
                value_node.start_mark.line + 1,
                value_node.start_mark.column + 1,
            )

        # Add location information inside the dict
        mapping[LOCATION_KEY] = (
            self.filename,
            node.start_mark.line + 1,
            node.start_mark.column + 1,
        )
        mapping[FIELD_LOCATIONS_KEY] = field_mapping
        return mapping
