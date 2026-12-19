from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from .reference_loader import (
    DreamKrateApplyReferenceImages,
    DreamKrateIdeogram46ReferenceSettings,
    DreamKrateReferenceLoader,
)

for node in (DreamKrateReferenceLoader, DreamKrateIdeogram46ReferenceSettings, DreamKrateApplyReferenceImages):
    schema = node.define_schema()
    NODE_CLASS_MAPPINGS[schema.node_id] = node
    NODE_DISPLAY_NAME_MAPPINGS[schema.node_id] = schema.display_name

WEB_DIRECTORY = "./js"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
