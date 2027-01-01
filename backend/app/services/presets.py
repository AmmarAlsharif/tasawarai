import re
import unicodedata
from datetime import datetime, timezone

PLATFORM_PRESETS: dict[str, tuple[int, int, str]] = {
    "instagram_post":       (1080, 1080, "Instagram Post"),
    "instagram_story":      (1080, 1920, "Instagram Story"),
    "instagram_reel_cover": (1080, 1920, "Instagram Reel Cover"),
    "facebook_post":        (1200,  630, "Facebook Post"),
    "facebook_cover":       ( 820,  312, "Facebook Cover"),
    "facebook_story":       (1080, 1920, "Facebook Story"),
    "twitter_post":         (1200,  675, "Twitter Post"),
    "twitter_header":       (1500,  500, "Twitter Header"),
    "linkedin_post":        (1200,  627, "LinkedIn Post"),
    "linkedin_banner":      (1584,  396, "LinkedIn Banner"),
    "tiktok_video_cover":   (1080, 1920, "TikTok Video Cover"),
    "youtube_thumbnail":    (1280,  720, "YouTube Thumbnail"),
    "youtube_banner":       (2560, 1440, "YouTube Banner"),
}

PRESET_TO_ASPECT_RATIO: dict[str, str] = {
    "instagram_post":       "1:1",
    "instagram_story":      "9:16",
    "instagram_reel_cover": "9:16",
    "facebook_story":       "9:16",
    "tiktok_video_cover":   "9:16",
    "facebook_post":        "16:9",
    "twitter_post":         "16:9",
    "linkedin_post":        "16:9",
    "youtube_thumbnail":    "16:9",
    "twitter_header":       "16:9",
    "facebook_cover":       "16:9",
    "linkedin_banner":      "16:9",
    "youtube_banner":       "16:9",
}

MODEL_FOR_PROVIDER: dict[str, str] = {
    "openai": "gpt-image-2.6-flare",
    "gemini": "gemini-3-pro-image",
}

# Characters that sit inside words but add nothing to a filename: Arabic vowel
# marks and tatweel, the zero-width joiner, and emoji variation selectors.
# Dropped rather than hyphenated so they do not split the word.
_BRAND_NAME_DROPPED = re.compile(
    r"[\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e4\u06e7\u06e8\u06ea-\u06ed"
    r"\u200d\ufe00-\ufe0f]"
)
# Letters, combining marks (vowel signs in Hindi, Thai, ...) and decimal digits.
_BRAND_NAME_KEPT_CATEGORIES = {"Lu", "Ll", "Lt", "Lm", "Lo", "Mn", "Mc", "Nd"}


def sanitize_brand_name(raw: str) -> str:
    # NFC first: a decomposed letter (alef + madda) must not lose its mark below.
    # Turkish dotted I is mapped by hand: lower() leaves a stray combining dot.
    name = unicodedata.normalize("NFC", raw).replace("\u0130", "i").lower()
    name = _BRAND_NAME_DROPPED.sub("", name)
    hyphenated = "".join(
        ch if unicodedata.category(ch) in _BRAND_NAME_KEPT_CATEGORIES else "-"
        for ch in name
    )
    cleaned = re.sub(r"-+", "-", hyphenated).strip("-")
    return cleaned[:40].rstrip("-") or "brand"


def build_download_filename(
    brand_name: str, preset_identifier: str, completed_at: datetime
) -> str:
    ts = completed_at.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{sanitize_brand_name(brand_name)}-{preset_identifier}-{ts}.png"
