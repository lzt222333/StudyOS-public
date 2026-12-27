"""一个用户动作对应一次模型请求；所有建议只返回给界面。"""

import logging

from studyos.ai.context import ContextBuilder
from studyos.ai.classroom_types import ClassSessionSummary
from studyos.ai.prompts import (
    ASK_INSTRUCTIONS, CLASSROOM_SUMMARY_INSTRUCTIONS, DIAGNOSE_INSTRUCTIONS,
    ORGANIZE_INSTRUCTIONS,
)
from studyos.ai.proposals import MistakeDiagnosisProposal, ProblemOrganizationProposal
from studyos.ai.provider import AIProvider
from studyos.ai.types import AIContextPack, AIRequest, StudyOSAIAnswer


LOGGER = logging.getLogger(__name__)


def ask_studyos(provider: AIProvider, context: AIContextPack, question: str,
                history: list[dict[str, str]] | None = None) -> StudyOSAIAnswer:
    """回答中的证据键在本地过滤，不能凭模型名称展示证据。"""
    request = AIRequest(instructions=ASK_INSTRUCTIONS, prompt=question,
                        context=context, history=(history or [])[-20:])
    answer = provider.generate_structured(request, StudyOSAIAnswer)
    valid = [item.key for item in context.evidence(answer.evidence_keys)]
    if len(valid) != len(set(answer.evidence_keys)):
        LOGGER.warning("AI answer contained invalid evidence keys")
    answer.evidence_keys = valid
    if context.truncated and not any("截断" in item or "不完整" in item for item in answer.limitations):
        answer.limitations.append("本次上下文已截断，回答可能不覆盖全部学习数据。")
    return answer


def summarize_classroom(provider: AIProvider,
                        context: AIContextPack) -> ClassSessionSummary:
    """只生成并校验结构化课后总结；持久化由应用层随后执行。"""
    request = AIRequest(instructions=CLASSROOM_SUMMARY_INSTRUCTIONS,
                        prompt="请只根据这节课堂的活动生成课后总结和可选长期记忆建议。",
                        context=context)
    summary = provider.generate_structured(request, ClassSessionSummary)
    fact_keys = {item.key for item in context.items if item.kind == "fact"}
    summary.evidence_keys = [item.key for item in context.evidence(summary.evidence_keys)
                             if item.key in fact_keys]
    for candidate in summary.memory_candidates:
        candidate.evidence_keys = [item.key for item in context.evidence(candidate.evidence_keys)
                                   if item.key in fact_keys]
    if context.truncated and not any("截断" in item or "不完整" in item
                                     for item in summary.limitations):
        summary.limitations.append("本节课堂上下文已截断，记录可能不完整。")
    return summary


def organize_problem(provider: AIProvider, builder: ContextBuilder, problem_id: int
                     ) -> tuple[ProblemOrganizationProposal, AIContextPack]:
    """只生成提案，不调用任何写入 Service。"""
    context = builder.build_problem_context(problem_id)
    request = AIRequest(instructions=ORGANIZE_INSTRUCTIONS,
                        prompt="请整理这道题并提出可编辑建议。", context=context)
    proposal = provider.generate_structured(request, ProblemOrganizationProposal)
    return proposal, context


def diagnose_mistake(provider: AIProvider, builder: ContextBuilder, mistake_id: int
                     ) -> tuple[MistakeDiagnosisProposal, AIContextPack]:
    """只分析一次错题，过滤模型虚构的证据。"""
    context = builder.build_mistake_context(mistake_id)
    request = AIRequest(instructions=DIAGNOSE_INSTRUCTIONS,
                        prompt="请分析这次错误并提出可编辑建议。", context=context)
    proposal = provider.generate_structured(request, MistakeDiagnosisProposal)
    proposal.evidence_keys = [item.key for item in context.evidence(proposal.evidence_keys)]
    return proposal, context
