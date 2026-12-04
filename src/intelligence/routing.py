"""Execution routing: which provider, model and session configuration a
specialist's session runs on.

Routing is execution state. It is resolved downstream of every
engineering and organizational decision:

    a work requirement says      capability, role, objective, constraints,
                                 expected output
    staffing decides             the specialist (a retained member the
                                 Taskforce resolves, or an outside specialist
                                 the Project Manager selects)
    routing decides, last        provider, model, reasoning effort, native
                                 session arguments

Nothing here is part of a TaskContractRecord, a requirement, a project, a
workstream, a capability, a seat, a membership or a demonstration. A
specialist is an organizational identity; the route it executes on can be
replaced between any two attempts and none of those identities change.

The policy is declared in configuration::

    [routing]
    default    = "luna-6-max"      # every specialist session
    escalation = "opus-4-6-1m"     # work the organization escalates
    fallback   = ["sonnet"]        # only while the default is disabled
    utility    = "haiku"           # lightweight utility work
    escalate   = ["architecture"]  # capabilities (or "capability:role")
                                   # whose work runs on the escalation route

    [routing.routes.luna-6-max]
    agent  = "codex"               # the provider AutoSwarm launches
    model  = "gpt-6-luna"
    effort = "max"
    provider_args = ["--sandbox", "workspace-write"]
    developer_instructions = '''...'''   # what this route's sessions
                                         # are told before their task

Route names are the organization's own words. The identifiers inside a
route (agent, model, effort) are the provider's, passed through exactly.

``developer_instructions`` is the route's own prompt: what every session
on it is told about how that provider's session works here, before its
task. It is the provider's setting of that name (Codex re-sends it after
every compaction of the session). It travels with the route's other
native settings, so it reaches that provider's sessions only and is no
part of any contract: the frozen prompt of a piece of work is the same
bytes whatever route runs it. The transport hands it to the session as a
configuration layer in the session's own working directory, never on the
provider's command line, which cannot carry it
(``AutoSwarmTransport.PROJECT_LAYER_SETTINGS``). A provider that has no
such setting cannot carry one (``DEVELOPER_INSTRUCTION_PROVIDERS``).

The Engineer never sees any of it. Work runs on the escalation route in
two ways, and neither names a model:

    the organization's rule    ``escalate`` lists capabilities (or
                               "capability:role" pairs) whose work always
                               runs escalated
    the Project Manager's ask  a staffing decision for ONE assignment may
                               carry ``"escalation": "<class>"`` (one of
                               ESCALATION_CLASSES) with its rationale; the
                               request is recorded with the assignment and
                               routing resolves it
"""

import hashlib
import json
import re

ROUTE_CLASSES = ("default", "escalation", "fallback", "utility")

# What a Project Manager may ask for when one assignment's engineering
# problem needs more than the organization's standard execution depth.
# These are the Engineer's words: they describe the need, never a
# provider or a model. Routing resolves every one of them to the
# declared escalation route.
#
#   deep_reasoning   the problem needs deeper reasoning than standard
#                    work (a subtle design, a hard defect, a repair after
#                    standard-depth work failed verification)
#   high_context     the problem spans more of the system than standard
#                    work holds in view (architecture across many modules,
#                    a review of a large change)
ESCALATION_CLASSES = ("deep_reasoning", "high_context")

# Placeholders a route's provider_args may carry; the transport fills them
# for each session from the workspace it actually launches in
# (AutoSwarmTransport.SESSION_PLACEHOLDERS is the same list). ``{gate_ids}``
# is the beginning of this session's own command-gate ids (D-TF-99).
PLACEHOLDERS = ("{repo_git}", "{gate_pending}", "{gate_pending_real}",
                "{workspace}", "{gate_ids}")
# Anything that reads as a placeholder — a name in braces, however it is
# cased, with digits or hyphens — must be one a session can fill. A token
# that is none of these would stay in the arguments as literal text
# (F-TF-28). Braces around anything else (a provider's own inline table,
# ``{a=1}``) are the provider's syntax and are left alone.
_PLACEHOLDER = re.compile(r"\{[A-Za-z0-9_\-]+\}")

# Providers whose sessions take developer instructions as a native setting
# of that name. Codex lists ``developer_instructions`` in its configuration
# reference ("additional developer instructions injected into the
# session") and re-sends its developer setup after every compaction of a
# session (codex-handoff's README; observed 8 of 8 on 2026-09-30), so what
# a route says there holds from a session's first command to its last.
# Text in the task prompt does not: on 2026-11-30 a production session
# compacted 39 minutes in. The setting joins the route's native settings
# as ``-c developer_instructions="..."``, its value a TOML basic string,
# so the route recorded with an assignment holds it and a relaunch repeats
# it; the transport then writes it for the session as a project
# configuration layer instead of passing it on the command line.
DEVELOPER_INSTRUCTION_PROVIDERS = ("codex",)
INSTRUCTIONS_SETTING = "developer_instructions"


class RoutingError(Exception):
    """The routing policy is missing something or contradicts itself."""


def _text(value, what):
    if not (isinstance(value, str) and value.strip()):
        raise RoutingError("%s must be a non-empty string" % what)
    return value.strip()


def instruction_arguments(text):
    """A route's developer instructions as one of its native settings:
    the setting, and its text as a TOML basic string (every escape JSON
    writes is one TOML reads). Placeholders in the text stay as written:
    the transport fills them at launch, escaped for the string they sit
    in, and writes the setting as the session's configuration layer."""
    return ["-c", "%s=%s" % (INSTRUCTIONS_SETTING,
                             json.dumps(text, ensure_ascii=False))]


def instructions_in_args(args):
    """The developer instructions a route's native arguments carry, as
    configured (placeholders unfilled), or None: the text of its last
    ``-c developer_instructions="..."`` setting."""
    text = None
    args = list(args or [])
    for flag, setting in zip(args, args[1:]):
        if flag in ("-c", "--config") and isinstance(setting, str) and \
                setting.partition("=")[0].strip() == INSTRUCTIONS_SETTING:
            try:
                value = json.loads(setting.partition("=")[2].strip())
            except ValueError:
                continue
            text = value if isinstance(value, str) else None
    return text


def instruction_identity(text):
    """What a record says about a route's developer instructions: the
    sha256 of the text as configured (placeholders unfilled) and its
    length. The text itself is in the route's native arguments."""
    return {"sha256": "sha256:" + hashlib.sha256(
                text.encode("utf-8")).hexdigest(),
            "characters": len(text)}


def _instructions(name, provider, value, args):
    """A route's developer instructions as they are handed over, or a
    RoutingError saying why they cannot be."""
    where = "[routing.routes.%s] %s" % (name, INSTRUCTIONS_SETTING)
    if not (isinstance(value, str) and value.strip()):
        raise RoutingError("%s must be non-empty text" % where)
    if str(provider).casefold() not in DEVELOPER_INSTRUCTION_PROVIDERS:
        raise RoutingError(
            "%s is a setting of %s sessions; this route's agent is %s"
            % (where, " and ".join(DEVELOPER_INSTRUCTION_PROVIDERS),
               provider))
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    for char in text:
        if (ord(char) < 0x20 and char not in "\n\t") or ord(char) == 0x7f:
            raise RoutingError(
                "%s holds the control character U+%04X; only line ends and"
                " tabs can be handed over" % (where, ord(char)))
    for token in _PLACEHOLDER.findall(text):
        if token not in PLACEHOLDERS:
            raise RoutingError(
                "%s names %s; a name in braces is a placeholder, and the"
                " ones a session can fill are %s"
                % (where, token, ", ".join(PLACEHOLDERS)))
    for arg in args:
        if arg.partition("=")[0].strip() == INSTRUCTIONS_SETTING:
            raise RoutingError(
                "%s is also set in this route's provider_args; a route"
                " says it once" % where)
    return text


EXTRA_INSTRUCTIONS = "developer_instructions_extra"


def _extended(name, spec, routes):
    """Work order 7: a route may name another it ``extends``: it takes that
    route's agent, model, effort, provider_args and developer_instructions,
    replaces whatever it states itself, and appends its own
    ``developer_instructions_extra`` to the instructions. The browser
    research route is the Luna route with web search on and the external
    research rules added: one model, its own route identity."""
    if not isinstance(spec, dict) or "extends" not in spec:
        return spec
    base_name = spec.get("extends")
    base = routes.get(base_name) if isinstance(base_name, str) else None
    if not isinstance(base, dict):
        raise RoutingError("[routing.routes.%s] extends %r, which is not"
                           " declared" % (name, base_name))
    if "extends" in base:
        raise RoutingError("[routing.routes.%s] extends %s, which extends"
                           " another route; one level only" % (name,
                                                               base_name))
    merged = dict(base)
    for key, value in spec.items():
        if key not in ("extends", EXTRA_INSTRUCTIONS):
            merged[key] = value
    extra = spec.get(EXTRA_INSTRUCTIONS)
    if extra is not None:
        if not (isinstance(extra, str) and extra.strip()):
            raise RoutingError("[routing.routes.%s] %s must be text"
                               % (name, EXTRA_INSTRUCTIONS))
        merged[INSTRUCTIONS_SETTING] = (
            (merged.get(INSTRUCTIONS_SETTING) or "").rstrip("\n")
            + "\n\n" + extra.strip("\n") + "\n")
    return merged


def _route(name, spec):
    if not isinstance(spec, dict):
        raise RoutingError("[routing.routes.%s] must be a table" % name)
    provider = spec.get("agent") or spec.get("provider")
    provider = _text(provider, "[routing.routes.%s] agent" % name)
    model = spec.get("model")
    if model is not None:
        model = _text(model, "[routing.routes.%s] model" % name)
    effort = spec.get("effort")
    if effort is not None:
        effort = _text(effort, "[routing.routes.%s] effort" % name)
    args = spec.get("provider_args", [])
    if not (isinstance(args, list)
            and all(isinstance(a, str) and a for a in args)):
        raise RoutingError(
            "[routing.routes.%s] provider_args must be a list of strings"
            % name)
    for arg in args:
        for token in _PLACEHOLDER.findall(arg):
            if token not in PLACEHOLDERS:
                raise RoutingError(
                    "[routing.routes.%s] provider_args names %s; the"
                    " placeholders a session can fill are %s"
                    % (name, token, ", ".join(PLACEHOLDERS)))
    enabled = spec.get("enabled", True)
    if not isinstance(enabled, bool):
        raise RoutingError(
            "[routing.routes.%s] enabled must be true or false" % name)
    # The route's own prompt travels with its native arguments, so every
    # path that carries them carries it: the worker's recorded route, the
    # route recorded with an assignment at dispatch, a relaunch, a probe.
    instructions = spec.get(INSTRUCTIONS_SETTING)
    if instructions is not None:
        instructions = _instructions(name, provider, instructions, args)
        args = list(args) + instruction_arguments(instructions)
    route = {"name": name, "provider": provider, "model": model,
             "effort": effort, "provider_args": list(args),
             "enabled": enabled}
    if instructions is not None:
        # Present only on a route that carries instructions: every other
        # route is the plain data it was.
        route[INSTRUCTIONS_SETTING] = instructions
    return route


class RoutingPolicy:
    """The declared routes and which of them each class of work uses."""

    def __init__(self, routes, default, escalation=None, fallback=(),
                 utility=None, escalate=()):
        self._routes = {}
        for name, spec in routes.items():
            spec = _extended(name, spec, routes)
            self._routes[_text(name, "a route name")] = _route(name, spec)
        self.default = self._known(default, "default")
        self.escalation = self._known(escalation, "escalation") \
            if escalation is not None else None
        self.utility = self._known(utility, "utility") \
            if utility is not None else None
        if isinstance(fallback, str):
            fallback = [fallback]
        self.fallback = [self._known(name, "fallback")
                         for name in (fallback or [])]
        self.escalate = []
        for rule in escalate or []:
            rule = _text(rule, "an escalate rule")
            capability, _sep, role = rule.partition(":")
            self.escalate.append((capability, role or None))
        if self.escalate and self.escalation is None:
            raise RoutingError(
                "[routing] escalate names work to escalate but no"
                " escalation route is declared")

    def _known(self, name, what):
        name = _text(name, "[routing] %s" % what)
        if name not in self._routes:
            raise RoutingError(
                "[routing] %s names the route %r, which is not declared"
                " under [routing.routes]" % (what, name))
        return name

    @classmethod
    def from_config(cls, section):
        """The policy a ``[routing]`` table declares, or None when the
        configuration has none (every specialist then carries its own
        route, as before)."""
        if section is None:
            return None
        if not isinstance(section, dict):
            raise RoutingError("[routing] must be a table")
        routes = section.get("routes")
        if not (isinstance(routes, dict) and routes):
            raise RoutingError(
                "[routing] needs at least one route under [routing.routes]")
        if "default" not in section:
            raise RoutingError("[routing] needs a default route")
        return cls(routes, section["default"],
                   escalation=section.get("escalation"),
                   fallback=section.get("fallback", ()),
                   utility=section.get("utility"),
                   escalate=section.get("escalate", ()))

    # ------------------------------------------------------------ reads

    def names(self):
        return list(self._routes)

    def route(self, name):
        """One declared route, by name (a copy)."""
        if name not in self._routes:
            raise RoutingError("no route is declared as %r" % (name,))
        route = dict(self._routes[name])
        route["provider_args"] = list(route["provider_args"])
        return route

    def class_of(self, name):
        """The classes a route serves, in ROUTE_CLASSES order."""
        classes = []
        if name == self.default:
            classes.append("default")
        if name == self.escalation:
            classes.append("escalation")
        if name in self.fallback:
            classes.append("fallback")
        if name == self.utility:
            classes.append("utility")
        return classes

    def class_for(self, capability, role=None):
        """The route class one piece of work runs on: ``escalation`` when
        the declared rule names its capability (or capability and role),
        otherwise ``default``. A function of the work's capability and
        role alone."""
        for rule_capability, rule_role in self.escalate:
            if rule_capability == capability and \
                    rule_role in (None, role):
                return "escalation"
        return "default"

    def resolve(self, route_class="default"):
        """The route a class of work executes on now.

        ``default`` is the default route, or while that is disabled the
        first enabled fallback, in the declared order. ``escalation`` is
        the escalation route, or while that is disabled whatever
        ``default`` resolves to. ``utility`` is the utility route.
        A class with no enabled route is an error, never a silent
        substitution."""
        if route_class not in ROUTE_CLASSES:
            raise RoutingError("unknown route class %r (one of %r)"
                               % (route_class, ROUTE_CLASSES))
        if route_class == "escalation" and self.escalation is not None \
                and self._routes[self.escalation]["enabled"]:
            return self._resolved(self.escalation, "escalation")
        if route_class == "utility":
            if self.utility is None or \
                    not self._routes[self.utility]["enabled"]:
                raise RoutingError("no enabled utility route is declared")
            return self._resolved(self.utility, "utility")
        if route_class == "fallback":
            candidates = list(self.fallback)
        else:
            candidates = [self.default] + list(self.fallback)
        for position, name in enumerate(candidates):
            if self._routes[name]["enabled"]:
                served = route_class if route_class == "fallback" else (
                    "default" if position == 0 else "fallback")
                return self._resolved(name, served)
        raise RoutingError(
            "no enabled route for %s work: the default route %r is"
            " disabled and no fallback is enabled"
            % (route_class, self.default))

    def _resolved(self, name, served_as):
        route = self.route(name)
        route["served_as"] = served_as
        return route

    def instructions(self):
        """The routes that carry developer instructions, for the record a
        run keeps of them: {route name: {provider, sha256, characters}}.
        The sha256 is of the text as configured, placeholders unfilled."""
        out = {}
        for name, route in self._routes.items():
            text = route.get(INSTRUCTIONS_SETTING)
            if text:
                out[name] = dict(instruction_identity(text),
                                 provider=route["provider"])
        return out

    def describe(self):
        """The whole policy as plain data (for reports and preflight)."""
        return {
            "default": self.default,
            "escalation": self.escalation,
            "fallback": list(self.fallback),
            "utility": self.utility,
            "escalate": ["%s:%s" % (c, r) if r else c
                         for c, r in self.escalate],
            "routes": [dict(self.route(name),
                            classes=self.class_of(name))
                       for name in self._routes],
        }


def route_identity(route):
    """The words that identify a route in a record: its name, and the
    provider's own identifiers exactly as they were passed."""
    if not route:
        return None
    return {key: route.get(key)
            for key in ("name", "provider", "model", "effort", "served_as")
            if route.get(key) is not None}
