"""Vision grounding helpers: local RapidOCR, Set-of-Mark (SoM), and pluggable Grounding."""

from .grounding import (
    OmniParserGrounder,
    UITarsGrounder,
    VisualGrounder,
    clear_grounder,
    click_element,
    get_grounder,
    is_grounding_available,
    locate_element_on_screen,
    parse_grounding_response,
    register_grounder,
)
from .ocr import (
    clear_ocr_cache,
    click_text,
    compute_frame_dhash,
    extract_text_boxes,
    find_text_on_screen,
    hamming_distance,
    is_ocr_available,
    wait_for_text,
)
from .som import (
    annotate_som_image,
    collect_som_marks,
    get_last_som_marks,
    get_som_mark,
)

__all__ = [
    "is_ocr_available",
    "clear_ocr_cache",
    "compute_frame_dhash",
    "hamming_distance",
    "extract_text_boxes",
    "find_text_on_screen",
    "click_text",
    "wait_for_text",
    "collect_som_marks",
    "annotate_som_image",
    "get_last_som_marks",
    "get_som_mark",
    "VisualGrounder",
    "OmniParserGrounder",
    "UITarsGrounder",
    "parse_grounding_response",
    "register_grounder",
    "get_grounder",
    "clear_grounder",
    "is_grounding_available",
    "locate_element_on_screen",
    "click_element",
]
