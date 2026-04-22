"""
Agents Package.

Exposes the 7-agent AI pipeline and the orchestrator:

1. SmartFileParser — deterministic file scanning + structural extraction
2. StructuralExtractor — AST/tree-sitter/regex skeleton extraction
3. ImportGraphBuilder — deterministic import dependency graph
4. ContextGenerator — per-file LLM summarization with token budgets
5. CommitAnalyzer — git history analysis
6. ContextCombiner — graph-aware hierarchical condensing
7. ProjectExplainer — architecture/TODOs/next step

Pipeline: SnapshotPipeline — orchestrates the enhanced pipeline.
"""

from app.agents.file_parser import SmartFileParser
from app.agents.structural_extractor import StructuralExtractor
from app.agents.import_graph_builder import ImportGraphBuilder
from app.agents.context_generator import ContextGenerator
from app.agents.commit_analyzer import CommitAnalyzer
from app.agents.context_combiner import ContextCombiner
from app.agents.project_explainer import ProjectExplainer
from app.agents.pipeline import SnapshotPipeline

__all__ = [
    "SmartFileParser",
    "StructuralExtractor",
    "ImportGraphBuilder",
    "ContextGenerator",
    "CommitAnalyzer",
    "ContextCombiner",
    "ProjectExplainer",
    "SnapshotPipeline",
]
