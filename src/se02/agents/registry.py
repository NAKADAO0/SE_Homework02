"""Only trusted application code registers agents. Run data selects names, never modules."""

from collections.abc import Mapping
from typing import Protocol

from se02.domain import ValidationError
from se02.domain.graph import validate_parallel
from se02.domain.parallel import AgentSpec, Findings, ReviewInput
from .inspectors import ComplexityAgent, SignatureAgent


class ReviewExtension(Protocol):
    role: str

    def run(self, ctx: ReviewInput) -> Findings: ...


class ReviewRegistry:
    def __init__(self, agents: Mapping[str, ReviewExtension] | None = None):
        self._specs = {}
        self._agents = {}
        for agent in (SignatureAgent(), ComplexityAgent()):
            self._add(agent.role, agent)
        if agents is not None:
            if not isinstance(agents, Mapping):
                raise ValidationError("Expected a mapping of review agents")
            for name, agent in agents.items():
                self._add(name, agent)

    def _add(self, name, agent):
        if (not isinstance(name, str) or name in self._agents or getattr(agent, "role", None) != name
                or not callable(getattr(agent, "run", None))):
            raise ValidationError("Registered agents require a unique matching role and a run method")
        spec = getattr(agent, "spec", None)
        if spec is None:
            spec = AgentSpec(role=name, label=name, description="本机注册的只读核对角色。")
        if not isinstance(spec, AgentSpec) or spec.role != name:
            raise ValidationError("Review agent specification does not match its role")
        self._agents[name] = agent
        self._specs[name] = spec

    @property
    def specs(self) -> tuple[AgentSpec, ...]:
        return tuple(self._specs.values())

    def get(self, role: str) -> ReviewExtension:
        if role not in self._agents:
            raise ValidationError("流程包含当前服务没有注册的核对角色。")
        return self._agents[role]

    def select(self, names: tuple[str, ...]) -> tuple[AgentSpec, ...]:
        validate_parallel(names)
        for name in names:
            self.get(name)
        return tuple(self._specs[name] for name in names)
