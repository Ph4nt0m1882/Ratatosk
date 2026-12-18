"""Auto-registration of Ratatosk builtin modules."""

from ratatosk.modules.builtin.mlflow import MLflowModuleRuntime
from ratatosk.modules.registry import module_registry

_registered = False


def register_builtin_modules() -> None:
    global _registered
    if _registered:
        return
    module_registry.register_builtin(MLflowModuleRuntime())
    _registered = True
