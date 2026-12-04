# services/context
"""Context Builder：把状态/候选整理成 ContextSlice，不直接调主模型。"""
from .anchor import current_body, quote_candidate, quote_of
from .builder import build_context, build_context_text, build_persona
from .meme import build_meme_context, parse_meme_choice
from .style import build_style_context, parse_style_choice

__all__ = [
    "quote_of", "quote_candidate", "current_body",
    "build_context", "build_context_text", "build_persona",
    "build_style_context", "parse_style_choice",
    "build_meme_context", "parse_meme_choice",
]
