"""One LinkML loader is one session. No shared global cache."""

import json

from linkml.validator.plugins import ValidationPlugin, JsonschemaValidationPlugin
from linkml.validator.report import Severity, ValidationResult
from .engine import validate, read
from .incremental import Session
from .native import prepare


class IncrementalValidationPlugin(ValidationPlugin):
    def __init__(
        self,
        *,
        catalog=None,
        rules=None,
        base=None,
        mode="snapshot",
        structural="strict",
        strategy="auto",
        explain=False,
        hydrate=None,
    ):
        if mode not in ("snapshot", "patch", "events") or (mode == "snapshot") != (
            base is None
        ):
            raise ValueError("patch and events require a base")
        if structural not in ("strict", "official") or (
            structural == "official" and mode != "snapshot"
        ):
            raise ValueError("official structural checks require snapshot mode")
        self.catalog = catalog
        self.strategy, self.explain, self.hydrate = strategy, explain, hydrate
        if hydrate is not None and (mode != "snapshot" or not callable(hydrate)):
            raise ValueError("hydrate requires a callable and snapshot mode")
        self.impact = {}
        self.mode, self.rules, self.base = mode, rules, base
        self.official = (
            JsonschemaValidationPlugin(closed=True)
            if structural == "official"
            else None
        )
        self.session = None
        self.stats = None

    def canonical(self, data):
        if "document" in self.bundle:
            from .document import flatten

            return flatten(self.bundle, data, self.loaded_catalog)
        if self.loaded_catalog:
            raise ValueError("catalog only for nested documents")
        if not isinstance(data, dict) or set(data) - set(self.mapping):
            raise ValueError("unexpected collection in snapshot")
        return {self.mapping[k]: v for k, v in data.items()}

    def pre_process(self, context):
        self.loaded_catalog = (
            read(self.catalog)
            if self.catalog is not None and not isinstance(self.catalog, dict)
            else self.catalog
        )
        self.bundle, self.mapping = prepare(
            context.schema_view, context.target_class, self.rules
        )
        self.session = None
        self.stats = None
        if self.base is not None:
            data = read(self.base) if not isinstance(self.base, dict) else self.base
            if self.mode == "patch":
                from .patch import PatchSession

                self.session = PatchSession(
                    self.bundle, data, catalog=self.loaded_catalog, mode=self.strategy
                )
            else:
                self.session = Session(self.bundle, self.canonical(data))

    def process(self, instance, context):
        if self.mode == "snapshot":
            if self.official:
                errors = list(self.official.process(instance, context))
                if errors:
                    yield from errors
                    return
            try:
                rows = self.canonical(instance)
                if self.hydrate is not None:
                    rows = self.hydrate(rows)
            except ValueError as err:
                yield ValidationResult(
                    type="DOCUMENT", severity=Severity.ERROR, message=str(err)
                )
                return
            report = validate(
                self.bundle,
                rows,
                _official_checked=bool(self.official)
                and self.hydrate is None
                and "document" not in self.bundle,
            )
        else:
            name = "patch" if self.mode == "patch" else "ops"
            if set(instance) != {"revision", name}:
                raise ValueError("invalid event envelope")
            out = self.session.apply(
                instance[name],
                expected_revision=instance["revision"],
                explain=self.explain,
            )
            self.stats = out["stats"]
            self.impact = out.get("impact", {})
            report = out["report"]
        for e in report["results"]:
            yield ValidationResult(
                type=e["code"],
                severity=Severity.WARN
                if e["severity"] == "WARNING"
                else Severity.ERROR,
                message=f"{e['code']} {e['focus']} {e['path']} {e['message']}".strip(),
                instantiates=e["focus"].split("/")[0],
                context=[e["focus"], e["path"]]
                + (
                    [json.dumps(self.impact[e["code"]], ensure_ascii=False)]
                    if e["code"] in self.impact
                    else []
                ),
            )

    def post_process(self, context):
        self.session = None
