"""Converter registry builder."""

from __future__ import annotations

import functools

from .archives import register_archive_converters
from .data import register_data_converters
from .documents import register_document_converters
from .graph import ConversionGraph
from .images import register_image_converters
from .media import register_media_converters


@functools.lru_cache(maxsize=1)
def build_graph() -> ConversionGraph:
    graph = ConversionGraph()
    register_document_converters(graph)
    register_image_converters(graph)
    register_media_converters(graph)
    register_data_converters(graph)
    register_archive_converters(graph)
    return graph
