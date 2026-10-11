from pydantic import Field, model_validator

from chapterflow.domain.base import DomainModel
from chapterflow.domain.enums import ContentStatus


class RoadmapNode(DomainModel):
    node_id: str = Field(min_length=1, max_length=128)
    topic: str = Field(min_length=1, max_length=300)
    expected_capability: str = Field(min_length=1, max_length=1000)
    target_competency_ids: tuple[str, ...] = Field(min_length=1)
    prerequisite_node_ids: tuple[str, ...] = ()
    content_status: ContentStatus = ContentStatus.PENDING

    @model_validator(mode="after")
    def require_unique_target_competencies(self) -> "RoadmapNode":
        if len(self.target_competency_ids) != len(set(self.target_competency_ids)):
            raise ValueError("target_competency_ids must be unique within a roadmap node")
        return self


class Roadmap(DomainModel):
    version: int = Field(ge=1)
    learning_goal: str = Field(min_length=1, max_length=2000)
    nodes: tuple[RoadmapNode, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_graph(self) -> "Roadmap":
        node_ids = [node.node_id for node in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("node_id must be unique within a roadmap")

        normalized_topics = [node.topic.casefold() for node in self.nodes]
        if len(normalized_topics) != len(set(normalized_topics)):
            raise ValueError("topic must be unique within a roadmap")

        known_ids = set(node_ids)
        for node in self.nodes:
            prerequisites = node.prerequisite_node_ids
            if len(prerequisites) != len(set(prerequisites)):
                raise ValueError(f"prerequisite ids must be unique for node {node.node_id}")
            if node.node_id in prerequisites:
                raise ValueError(f"a node cannot be its own prerequisite: {node.node_id}")
            unknown_ids = set(prerequisites) - known_ids
            if unknown_ids:
                unknown = ", ".join(sorted(unknown_ids))
                raise ValueError(f"unknown prerequisite ids for node {node.node_id}: {unknown}")

        self._ensure_acyclic()
        return self

    def _ensure_acyclic(self) -> None:
        prerequisites_by_node = {
            node.node_id: node.prerequisite_node_ids for node in self.nodes
        }
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node_id: str) -> None:
            if node_id in visiting:
                raise ValueError("roadmap prerequisite graph must not contain a cycle")
            if node_id in visited:
                return
            visiting.add(node_id)
            for prerequisite_id in prerequisites_by_node[node_id]:
                visit(prerequisite_id)
            visiting.remove(node_id)
            visited.add(node_id)

        for node_id in prerequisites_by_node:
            visit(node_id)
