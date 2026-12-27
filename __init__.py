from .webm import AdvWEBM
from .avif import AdvAVIF
from .webp import AdvWEBP
from .jxl import AdvJXL
from .bgrem import AdvAnimBGREM
from .imgpath import AdvLoadImagePath
from .counter import AdvAnimCounter
from .frameskip import AdvAnimFrameskip

NODE_CLASS_MAPPINGS = {
    "advAnim_WEBM": AdvWEBM,
    "advAnim_AVIF": AdvAVIF,
    "advAnim_WEBP": AdvWEBP,
    "advAnim_JXL": AdvJXL,
    "advAnim_BGREM": AdvAnimBGREM,
    "advAnim_LoadImagePath": AdvLoadImagePath,
    "advAnim_Counter": AdvAnimCounter,
    "advAnim_Frameskip": AdvAnimFrameskip,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "advAnim_WEBM": "advAnim WEBM",
    "advAnim_AVIF": "advAnim AVIF",
    "advAnim_WEBP": "advAnim WEBP",
    "advAnim_JXL": "advAnim JXL",
    "advAnim_BGREM": "advAnim BGREM",
    "advAnim_LoadImagePath": "advAnim Load Image(s)",
    "advAnim_Counter": "advAnim Counter",
    "advAnim_Frameskip": "advAnim Frameskip",
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

WEB_DIRECTORY = "./web"
