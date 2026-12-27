"""Safe loading, unloading and notification bridge for feature modules."""

from __future__ import annotations

import re
from typing import Any, Iterable

from modules.registry import MODULES, ModuleDefinition

from core.logger import get_logger

logger = get_logger("modules")

_MODULE_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class ModuleLoader:
    """Loads available registry modules as discord.py extensions.

    The loader deliberately accepts only module keys from the central registry,
    never arbitrary import paths. One failing module is logged and reported to
    the dashboard without preventing other modules from loading.
    """

    def __init__(
        self,
        bot: Any,
        definitions: Iterable[ModuleDefinition] = MODULES,
    ) -> None:
        self.bot = bot
        self._definitions: dict[str, ModuleDefinition] = {
            definition.key: definition
            for definition in definitions
            if definition.available and definition.extension
        }
        self._errors: dict[str, str] = {}
        self._loaded_once: set[str] = set()

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    def available_keys(self) -> list[str]:
        return list(self._definitions)

    def extension_for(self, key: str) -> str | None:
        definition = self._definitions.get(key)
        return definition.extension if definition else None

    def is_loaded(self, key: str) -> bool:
        extension = self.extension_for(key)
        return bool(extension and extension in self.bot.extensions)

    def loaded_modules(self) -> list[str]:
        return [key for key in self._definitions if self.is_loaded(key)]

    def errors(self) -> dict[str, str]:
        return dict(self._errors)

    def status(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for key, definition in self._definitions.items():
            loaded = self.is_loaded(key)
            result.append(
                {
                    "key": key,
                    "name": definition.name,
                    "version": definition.version,
                    "loaded": loaded,
                    "error": self._errors.get(key),
                }
            )
        return result

    def _find_cog(self, key: str) -> Any | None:
        for cog in getattr(self.bot, "cogs", {}).values():
            if getattr(cog, "MODULE_KEY", None) == key:
                return cog
        return None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def _validate_key(self, key: str) -> ModuleDefinition:
        if not isinstance(key, str) or not _MODULE_KEY_PATTERN.match(key):
            raise ValueError("Invalid module key.")
        definition = self._definitions.get(key)
        if definition is None or definition.extension is None:
            raise ValueError(f"Module '{key}' is not an available module.")
        return definition

    async def load(self, key: str) -> bool:
        try:
            definition = self._validate_key(key)
        except ValueError as exc:
            logger.warning("Module load rejected: %s", exc)
            return False
        extension = definition.extension
        assert extension is not None

        if extension in self.bot.extensions:
            self._errors.pop(key, None)
            return True
        try:
            await self.bot.load_extension(extension)
        except Exception as exc:  # noqa: BLE001 - isolate module failures
            self._errors[key] = f"{type(exc).__name__}: {exc}"
            logger.exception("Failed to load module '%s' (%s)", key, extension)
            return False

        self._loaded_once.add(key)
        self._errors.pop(key, None)
        logger.info(
            "Loaded module '%s' v%s (%s)",
            definition.name,
            definition.version,
            extension,
        )
        return True

    async def load_all(self) -> dict[str, bool]:
        results: dict[str, bool] = {}
        for key in self._definitions:
            results[key] = await self.load(key)
        loaded = [key for key, ok in results.items() if ok]
        failed = [key for key, ok in results.items() if not ok]
        logger.info(
            "Module loading complete: %s loaded, %s failed%s",
            len(loaded),
            len(failed),
            f" ({', '.join(failed)})" if failed else "",
        )
        return results

    async def unload(self, key: str) -> bool:
        try:
            definition = self._validate_key(key)
        except ValueError as exc:
            logger.warning("Module unload rejected: %s", exc)
            return False
        extension = definition.extension
        assert extension is not None
        if extension not in self.bot.extensions:
            return True
        try:
            await self.bot.unload_extension(extension)
        except Exception as exc:  # noqa: BLE001
            self._errors[key] = f"{type(exc).__name__}: {exc}"
            logger.exception("Failed to unload module '%s'", key)
            return False
        self._errors.pop(key, None)
        logger.info("Unloaded module '%s' (%s)", definition.name, extension)
        return True

    async def reload(self, key: str) -> bool:
        try:
            definition = self._validate_key(key)
        except ValueError as exc:
            logger.warning("Module reload rejected: %s", exc)
            return False
        extension = definition.extension
        assert extension is not None
        try:
            await self.bot.reload_extension(extension)
        except Exception as exc:  # noqa: BLE001
            self._errors[key] = f"{type(exc).__name__}: {exc}"
            logger.exception("Failed to reload module '%s'", key)
            return False
        self._errors.pop(key, None)
        logger.info("Reloaded module '%s' v%s", definition.name, definition.version)
        return True

    # ------------------------------------------------------------------
    # Hooks invoked by the dashboard through the loader
    # ------------------------------------------------------------------
    async def notify_module_toggled(
        self, key: str, guild_id: int, enabled: bool
    ) -> bool:
        """Call an optional cog hook when a module is toggled for a guild."""

        cog = self._find_cog(key)
        hook = getattr(cog, "on_module_toggled", None) if cog is not None else None
        if not callable(hook):
            return False
        try:
            await hook(int(guild_id), bool(enabled))
            return True
        except Exception:  # noqa: BLE001 - settings are already persisted
            logger.exception(
                "Module '%s' failed while handling a toggle for guild %s",
                key,
                guild_id,
            )
            return False

    async def notify_config_changed(self, key: str, guild_id: int) -> bool:
        """Call an optional cog hook after its guild configuration is saved."""

        cog = self._find_cog(key)
        hook = getattr(cog, "on_config_changed", None) if cog is not None else None
        if not callable(hook):
            return False
        try:
            await hook(int(guild_id))
            return True
        except Exception:  # noqa: BLE001
            logger.exception(
                "Module '%s' failed while handling a configuration change for guild %s",
                key,
                guild_id,
            )
            return False

    async def get_module_runtime(self, key: str, guild_id: int) -> dict[str, Any] | None:
        """Ask a loaded cog for a read-only runtime snapshot for the dashboard."""

        cog = self._find_cog(key)
        hook = getattr(cog, "dashboard_runtime", None) if cog is not None else None
        if not callable(hook):
            return None
        try:
            data = await hook(int(guild_id))
        except Exception:  # noqa: BLE001
            logger.exception(
                "Module '%s' failed while building dashboard runtime for guild %s",
                key,
                guild_id,
            )
            return None
        return data if isinstance(data, dict) else None
