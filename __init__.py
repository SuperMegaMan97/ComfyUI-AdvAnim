from .webm import AdvWEBM
from .avif import AdvAVIF
from .webp import AdvWEBP
from .jxl import AdvJXL
from .bgrem import AdvAnimBGREM
from .imgpath import AdvLoadImagePath
from .animation import AdvLoadAnimation, AdvPreviewAnim
from .counter import AdvAnimCounter
from .frameskip import AdvAnimFrameskip
from .smartscale import AdvAnimSmartScale
from .metadata_parse import AdvAnimMetadataParse

NODE_CLASS_MAPPINGS = {
    "advAnim_WEBM": AdvWEBM,
    "advAnim_AVIF": AdvAVIF,
    "advAnim_WEBP": AdvWEBP,
    "advAnim_JXL": AdvJXL,
    "advAnim_BGREM": AdvAnimBGREM,
    "advAnim_LoadImagePath": AdvLoadImagePath,
    "advAnim_LoadAnimation": AdvLoadAnimation,
    "advAnim_PreviewAnim": AdvPreviewAnim,
    "advAnim_Counter": AdvAnimCounter,
    "advAnim_Frameskip": AdvAnimFrameskip,
    "advAnim_SmartScale": AdvAnimSmartScale,
    "advAnim_MetadataParse": AdvAnimMetadataParse,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "advAnim_WEBM": "advAnim Save WEBM",
    "advAnim_AVIF": "advAnim Save AVIF",
    "advAnim_WEBP": "advAnim Save WEBP",
    "advAnim_JXL": "advAnim Save JXL",
    "advAnim_BGREM": "advAnim BGREM",
    "advAnim_LoadImagePath": "advAnim Load Image(s)",
    "advAnim_LoadAnimation": "advAnim Load Animation",
    "advAnim_PreviewAnim": "advAnim Preview Anim",
    "advAnim_Counter": "advAnim Counter",
    "advAnim_Frameskip": "advAnim Frameskip",
    "advAnim_SmartScale": "advAnim Smart Scale",
    "advAnim_MetadataParse": "advAnim Metadata Parse",
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

WEB_DIRECTORY = "./web"
