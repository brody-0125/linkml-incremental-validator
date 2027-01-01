"""One LinkML loader is one session. No shared global cache."""

import json

from linkml.validator.plugins import ValidationPlugin, JsonschemaValidationPlugin
from linkml.validator.report import Severity, ValidationResult
from linkml.validator.validation_context import ValidationContext
from .engine import validate, read
from .incremental import Session
from .native import prepare


class _ExtraSlotsContext(ValidationContext):
    """Restore the explicit root policy without editing LinkML's shared schema."""

    def __init__(self, context, policy):
        super().__init__(context.schema_view.schema, context.target_class)
        self.policy = policy

    def json_schema_validator(self, **options):
        validator = super().json_schema_validator(**options)
        return validator.evolve(schema={**validator.schema, "additionalProperties": self.policy})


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
        if mode not in ("snapshot", "patch", "events", "compare") or (mode == "snapshot") != (
            base is None
        ):
            raise ValueError("patch, events and compare require a base")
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
        self.extra_context = None
        if self.official and "document" in self.bundle:
            policy = self.bundle["model"][context.target_class]["shape"]["additionalProperties"]
            if policy is not False:
                self.extra_context = _ExtraSlotsContext(context, policy)
        self.session = None
        self.stats = None
        if self.mode == "compare":
            from .impact_snapshots import load_base
            from .patch import PatchSession

            self.session = PatchSession(
                self.bundle,
                self.base if isinstance(self.base, dict) else load_base(self.base),
                catalog=self.loaded_catalog,
                mode="incremental",
            )
        elif self.base is not None:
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
                errors = list(self.official.process(instance, self.extra_context or context))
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
        elif self.mode == "compare":
            from .impact_snapshots import compare
            from .patch import PatchSession

            try:
                candidate = PatchSession(
                    self.bundle, instance, catalog=self.loaded_catalog, mode="incremental"
                )
            except ValueError as err:
                yield ValidationResult(
                    type="DOCUMENT", severity=Severity.ERROR, message=str(err)
                )
                return
            out = compare(self.session, candidate)
            # Without attribution every finding stays visible, old or new.
            report = (
                dict(
                    results=[dict(e, status="introduced") for e in out["introduced"]]
                    + [dict(e, status="persisting") for e in out["persisting"]]
                )
                if out["assessment"] == "compared"
                else out["report"]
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
                severity=Severity.INFO
                if e.get("status") == "persisting"
                else Severity.WARN
                if e["severity"] == "WARNING"
                else Severity.ERROR,
                message=f"{e['code']} {e['focus']} {e['path']} {e['message']}".strip(),
                instantiates=e["focus"].split("/")[0],
                context=[e["focus"], e["path"]]
                + (
                    [json.dumps({"status": e["status"], "origin": e["origin"]})]
                    if "status" in e
                    else []
                )
                + (
                    [json.dumps(self.impact[e["code"]], ensure_ascii=False)]
                    if e["code"] in self.impact
                    else []
                ),
            )

    def post_process(self, context):
        self.extra_context = None
        self.session = None
