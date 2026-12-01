"""Migration adapter for the existing engine's isolated function namespaces."""
import types

from . import _legacy


LEGACY_FUNCTION_NAMES = tuple(
    name for name, value in vars(_legacy).items()
    if isinstance(value, types.FunctionType)
    and value.__module__ == _legacy.__name__ and name != "ui_pdf_registry"
)


def install_legacy_functions(namespace):
    """Install only extracted functions; preserve the application's registry/imports.

    Run after engine imports, before its CORE_FUNCTION_NAMES setup. The original
    bind_core() can then clone these functions into each request namespace.
    No application/session object is stored by this package.
    """
    for name in LEGACY_FUNCTION_NAMES:
        original = getattr(_legacy, name)
        clone = types.FunctionType(original.__code__, namespace, name,
                                   original.__defaults__, original.__closure__)
        clone.__kwdefaults__ = original.__kwdefaults__
        clone.__annotations__ = dict(original.__annotations__)
        clone.__doc__ = original.__doc__
        namespace[name] = clone
    return namespace


def bind_namespace(registry):
    """Create an independent library verifier namespace for one registry."""
    namespace = dict(vars(_legacy))
    namespace["ui_pdf_registry"] = lambda: registry
    return install_legacy_functions(namespace)
