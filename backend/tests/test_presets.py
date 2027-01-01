from datetime import datetime, timezone

import pytest

from app.services.presets import (
    MODEL_FOR_PROVIDER,
    PLATFORM_PRESETS,
    PRESET_TO_ASPECT_RATIO,
    build_download_filename,
    sanitize_brand_name,
)


def test_presets_has_exactly_13_entries():
    assert len(PLATFORM_PRESETS) == 13


def test_presets_dimensions_within_db_bounds():
    for key, (w, h, _label) in PLATFORM_PRESETS.items():
        assert 256 <= w <= 4096, f"{key} width out of range"
        assert 256 <= h <= 4096, f"{key} height out of range"


def test_every_preset_has_an_aspect_ratio():
    assert set(PLATFORM_PRESETS.keys()) == set(PRESET_TO_ASPECT_RATIO.keys())


def test_aspect_ratios_are_from_supported_set():
    supported = {"1:1", "9:16", "16:9"}
    for ratio in PRESET_TO_ASPECT_RATIO.values():
        assert ratio in supported


def test_model_for_provider():
    assert MODEL_FOR_PROVIDER == {
        "openai": "gpt-image-2.6-flare",
        "gemini": "gemini-3-pro-image",
    }


def test_sanitize_brand_name_simple():
    assert sanitize_brand_name("My Brand!") == "my-brand"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("日本語", "日本語"),
        ("Café Noir", "café-noir"),
        ("Cafe\u0301", "caf\u00e9"),
        ("Кофе Дом", "кофе-дом"),
        # Hindi and Thai vowel signs are combining marks, part of the word.
        ("हिन्दी चाय", "हिन्दी-चाय"),
        ("ร้านกาแฟ", "ร้านกาแฟ"),
        ("서울 카페", "서울-카페"),
        ("İstanbul", "istanbul"),
        # Sinhala joins letters with an invisible U+200D.
        ("\u0dc1\u0dca\u200d\u0dbb\u0dd3", "\u0dc1\u0dca\u0dbb\u0dd3"),
    ],
)
def test_sanitize_brand_name_keeps_all_languages(raw, expected):
    assert sanitize_brand_name(raw) == expected


def test_sanitize_brand_name_emoji_only_fallback():
    # The heart carries an invisible variation selector (U+FE0F).
    assert sanitize_brand_name("\u2764\ufe0f \U0001f680") == "brand"


def test_sanitize_brand_name_removes_unsafe_filename_characters():
    assert sanitize_brand_name('../日本\\語:*?"<>|\x00\u202e.exe') == "日本-語-exe"


def test_build_download_filename_fits_filesystem_limit():
    # Most filesystems cap names at 255 bytes; these characters take 4 each.
    dt = datetime(2026, 4, 11, 14, 30, 52, tzinfo=timezone.utc)
    for preset in PLATFORM_PRESETS:
        result = build_download_filename("\U00020000" * 60, preset, dt)
        assert len(result.encode("utf-8")) <= 255


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("تصور", "تصور"),
        ("مقهى الرياض", "مقهى-الرياض"),
        ("  «شركة» النور، للتجارة؟ ", "شركة-النور-للتجارة"),
        ("مطعم Basar 24", "مطعم-basar-24"),
        ("مقهى ٢٤", "مقهى-٢٤"),
        ("گالری پارس", "گالری-پارس"),
        # Vowel marks and tatweel are dropped, not turned into hyphens.
        ("شَرِكَة", "شركة"),
        ("جمـــال", "جمال"),
        # Alef + combining madda composes to a single letter.
        ("\u0627\u0653فاق", "\u0622فاق"),
    ],
)
def test_sanitize_brand_name_keeps_arabic(raw, expected):
    assert sanitize_brand_name(raw) == expected


def test_sanitize_brand_name_arabic_punctuation_only_fallback():
    assert sanitize_brand_name("،؛؟ـَ") == "brand"


def test_sanitize_brand_name_truncates_arabic_at_40():
    assert sanitize_brand_name("ب" * 39 + " " + "ت" * 10) == "ب" * 39


def test_sanitize_brand_name_only_punctuation_fallback():
    assert sanitize_brand_name("!!!---...") == "brand"


def test_sanitize_brand_name_truncation_at_40():
    raw = "A very long brand name with many many many words to test truncation"
    result = sanitize_brand_name(raw)
    assert len(result) <= 40
    assert not result.endswith("-")


def test_sanitize_brand_name_collapses_hyphens():
    assert sanitize_brand_name("foo  !! bar") == "foo-bar"


def test_build_download_filename_example_from_spec():
    dt = datetime(2026, 4, 11, 14, 30, 52, tzinfo=timezone.utc)
    result = build_download_filename("My Brand!", "instagram_post", dt)
    assert result == "my-brand-instagram_post-20260411-143052.png"


def test_build_download_filename_converts_to_utc():
    from datetime import timedelta, timezone as tz
    eastern = tz(timedelta(hours=-4))
    dt = datetime(2026, 4, 11, 10, 30, 52, tzinfo=eastern)
    result = build_download_filename("My Brand!", "instagram_post", dt)
    assert result == "my-brand-instagram_post-20260411-143052.png"


def test_build_download_filename_arabic_brand():
    dt = datetime(2026, 4, 11, 14, 30, 52, tzinfo=timezone.utc)
    result = build_download_filename("مقهى الرياض", "instagram_post", dt)
    assert result == "مقهى-الرياض-instagram_post-20260411-143052.png"
