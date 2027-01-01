-- The app offers these presets, but 00001 left them out, so a Generation using
-- one couldn't be stored. Alone in this file because a new enum value can't be
-- used in the transaction that adds it.

ALTER TYPE platform_preset_t ADD VALUE IF NOT EXISTS 'instagram_reel_cover';
ALTER TYPE platform_preset_t ADD VALUE IF NOT EXISTS 'facebook_cover';
ALTER TYPE platform_preset_t ADD VALUE IF NOT EXISTS 'tiktok_video_cover';
