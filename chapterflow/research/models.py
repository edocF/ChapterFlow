
from typing import Literal

from pydantic import BaseModel, Field


class SourceDoc(BaseModel):
    id: str
    url: str
    title: str=""
    tier: Literal["primary", "secondary", "unknown"]="unknown"

class Finding(BaseModel):
    id: str = ""
    sub_topic: str
    claim: str
    source_url: str
    source_id: str = ""
    excerpt: str
    qualification: str = ""

class EvidencePack(BaseModel):

    topic: str
    research_brief: str
    research_on: str
    queries_used: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    source_docs: list[SourceDoc] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

class ConductResearch(BaseModel):
    """派发一个独立的子研究员深入调研某个具体子问题。
    如需并行调研多个互不重叠的角度，请在同一次回复中并发调用多次 ConductResearch。
    """
    
    research_topic: str = Field(
        min_length=1,
        description=(            
            "详尽的子课题任务说明：必须包含具体要回答的问题、预期返回要点、建议来源类型和任务边界，"
            "避免只写几个零散关键词。"),
            )


class ThinkTool(BaseModel):
    """战略反思工具：在分析已有发现、识别信息缺口和决定下一步策略前调用。"""
    
    reflection: str = Field(
        min_length=1,
        description=("对当前研究进展的反思：已知什么、还缺什么、来源是否有冲突、下一步该如何行动。"),
    )


class ResearchComplete(BaseModel):
    """当已收集的证据足以覆盖研究简报的核心问题时调用，结束研究阶段。"""
    
    summary: str = Field(
        default="",
        description=("一句话说明为何认为研究已经充分，可以进入最终核验与打包阶段"),
    )
