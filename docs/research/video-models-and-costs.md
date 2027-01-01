# Which video models could we offer, and what do they cost?

Research for [issue #22](https://github.com/AmmarAlsharif/tasawarai/issues/22). Every source was checked on **1 January 2027**. Prices are US dollars before tax. Nothing was generated or bought, so quality and speed are untested here.

## Short answer

- **OpenAI is not an option.** Its Videos API and every Sora 2 model [shut down on 24 September 2026](https://developers.openai.com/api/docs/deprecations#2026-03-24-sora-2-video-generation-models-and-videos-api), with "no one-to-one replacement". The [old guide](https://developers.openai.com/api/docs/guides/video-generation) says its requests no longer work.
- **Gemini is, through Gemini Omni 1.2 Flash.** It works with a Gemini key that has billing set up, and costs about **$0.56** for 8 seconds at 720p. Veo 3.1 [shut down in the Gemini API on 22 October 2026](https://ai.google.dev/gemini-api/docs/deprecations).
- **Gemini has two gaps:** no square video, and only English is fully supported.
- **If those gaps matter, add one new Provider: fal.ai.** One fal key reaches several models that do square video and list Arabic.

## Shortlist to test

| | Model | Key | 8s at 720p | 8s at 1080p | Why test it |
| - | - | - | - | - | - |
| 1 | Gemini Omni 1.2 Flash | Gemini (existing) | **$0.56** | **$0.83** | No new key for Gemini Users, not a preview, cheapest of the four |
| 2 | MiniMax H3 Max | fal.ai (new) | **$0.64** (768p) | **$1.28** | Square video, close to Gemini's price, and fal reports very fast results |
| 3 | Kling 4.5 Preview | fal.ai (new) | No 720p. 480p draft: **$0.53** | **$1.97** | Names Arabic among its spoken languages, square video, cheap drafts |
| 4 | Seedance 2.6 Flash (optional) | fal.ai (new) | **$1.62** | **$3.27** | Square video, and the Seedance 2.6 series accepts Arabic prompts |

Start with 1 and 2. Test 3 if spoken Arabic matters. Test 4 only if the others disappoint.

One clip of each (Gemini and H3 Max at both sizes, Kling draft plus final, Seedance at 720p) comes to $1.39 + $1.92 + $2.50 + $1.62 = **$7.43**. Two rounds cost $14.86, inside the $20 cap. Accounts are prepaid, so the first top-up may be more than the clips use: Google's minimum is [usually $5](https://ai.google.dev/gemini-api/docs/billing). fal's minimum was not verified.

## Comparison

| | Gemini Omni 1.2 Flash | MiniMax H3 Max (fal) | Kling 4.5 Preview (fal) | Seedance 2.6 Flash (fal) |
| - | - | - | - | - |
| Length | 3 to 15s | Up to 15s | 3 to 45s | 4 to 30s |
| Resolution | 360p, 720p, 1080p and 4K (last two upscaled) | 480p, 768p, 1080p (refined from 768p) | 480p draft, 1080p | 720p, 1080p |
| 9:16 and 16:9 | Yes | Yes | Yes | Yes |
| 1:1 | **No** | Yes | Yes | Yes |
| Start from an image | Yes, output is 9:16 or 16:9 | Yes, output follows the image | Yes, image must be between 2:5 and 5:2 | Yes, output follows the image |
| Reference images | Up to 6 | Not on the endpoints checked | Up to 9, merged into a first frame | Up to 10, on a separate endpoint |
| Sound | Included | Included, can be turned off | Included | Included, can be turned off |
| Languages | English; others "not evaluated" | 11 including Arabic, stated for the base H3 model | Arabic listed | Arabic prompts listed for the 2.6 series |
| Status | Generally available, no shutdown date | No preview label | **Preview** | No preview label |
| Sources | [guide](https://ai.google.dev/gemini-api/docs/omni), [model](https://ai.google.dev/gemini-api/docs/models/gemini-omni-flash) | [text](https://fal.ai/models/minimax/h3-max/text-to-video/llms.txt), [image](https://fal.ai/models/minimax/h3-max/image-to-video/llms.txt), [languages](https://github.com/MiniMax-AI/MiniMax-H3) | [image](https://fal.ai/models/kling/v4.5-preview/image-to-video/llms.txt), [references](https://fal.ai/models/kling/v4.5-preview/reference-to-video/llms.txt), [languages](https://kling.ai/release-note/release-notes/Kling_4_5_Preview) | [text](https://fal.ai/models/bytedance/seedance-2.6/flash/text-to-video/llms.txt), [image](https://fal.ai/models/bytedance/seedance-2.6/flash/image-to-video/llms.txt), [references](https://fal.ai/models/bytedance/seedance-2.6/flash/reference-to-video/llms.txt), [languages](https://docs.byteplus.com/en/docs/ModelArk/1520757) |

## Worked costs

Cost is price per second × seconds.

| Model and size | Price per second | 5s | 8s |
| - | - | - | - |
| Gemini Omni, 720p | 5,792 tokens × $12 / 1M = $0.0695 | $0.35 | $0.56 |
| Gemini Omni, 1080p | 8,688 tokens × $12 / 1M = $0.1043 | $0.52 | $0.83 |
| H3 Max, 768p | $0.08 | $0.40 | $0.64 |
| H3 Max, 1080p | $0.16 | $0.80 | $1.28 |
| Kling 4.5, 480p draft | $0.066 | $0.33 | $0.53 |
| Kling 4.5, 1080p | $0.246 | $1.23 | $1.97 |
| Seedance 2.6 Flash, 720p | 1280 × 720 × 24 / 1024 = 21,600 tokens × $0.0094 / 1,000 = $0.203 | $1.02 | $1.62 |
| Seedance 2.6 Flash, 1080p | 1920 × 1080 × 24 / 1024 = 48,600 tokens × $0.0084 / 1,000 = $0.408 | $2.04 | $3.27 |

- Gemini also charges [$1.50 per million input tokens](https://ai.google.dev/gemini-api/docs/pricing#gemini-omni-1.2-flash) for the prompt and images, and $9 per million for any text output. These are normally small, but the total is an estimate.
- Turning a Kling draft into the 1080p final is charged again: $0.53 + $1.97 = $2.50 for 8 seconds.
- fal calls its Seedance token formula approximate.
- H3 Max can run up to about 0.7 seconds over the requested length. Whether the extra is billed was not verified.

## Fit with our Platform Presets

| Presets | Video shape | Fit |
| - | - | - |
| Instagram Story, Reel Cover, Facebook Story, TikTok Video Cover | 9:16 | All four models. 1080p matches the preset's 1080 × 1920; 720p is smaller |
| Instagram Post | 1:1 | Not Gemini, unless we crop or pad the clip |
| Twitter Post, YouTube Thumbnail | 16:9 | All four models |
| Facebook Post, LinkedIn Post | About 1.9:1 | 16:9 with a small crop |
| Facebook Cover, Twitter Header, LinkedIn Banner, YouTube Banner | Mostly very wide | Still-image slots by name. We should decide whether to offer video for them at all |

A square Brand image is a particular problem for Gemini, because it has no square output to match.

## How requests behave

### Gemini

- **Waiting:** a normal call stays open until the video is ready. Google's own sample tool [allows 10 minutes](https://github.com/google-gemini/gemini-skills/blob/main/skills/gemini-omni-flash-api/SKILL.md) by default. Our 2-minute Provider limit is risky.
- **Background mode:** the Interactions API can [run in the background, be checked by ID, and be cancelled](https://ai.google.dev/gemini-api/docs/background-execution), and has [webhooks](https://ai.google.dev/gemini-api/docs/webhooks). The page lists example models without naming Omni, so **support for Omni is unverified**.
- **Large files:** videos over 4 MB should be [fetched from a Google link](https://ai.google.dev/gemini-api/docs/omni#retrieving-videos-with-an-uri).
- **Typical time:** Google gives no figure. fal [reports 55 seconds](https://fal.ai/learn/tools/ai-image-to-video-generators-for-photoshoots) for one 10-second 720p clip, after two failed 1080p attempts. That is a single run on fal's service.
- **Failure or refusal:** Google's [billing table](https://ai.google.dev/gemini-api/docs/billing#am-i-charged-for-failed-requests) says errors and blocked prompts are free. A result stopped for safety is charged for input only. The table covers the API generally and does not mention video. Charges after cancelling a background request are unverified.
- **Storage:** paid projects keep stored requests for [55 days](https://ai.google.dev/gemini-api/docs/interactions-overview#data-storage-retention) by default. How long the separate video link lasts is unverified.

### fal.ai

- **Waiting:** requests join a [queue](https://fal.ai/docs/documentation/model-apis/inference/queue) and return an ID, which can be checked later, even from another process. Webhooks are supported.
- **Cancelling:** waiting requests are removed. For running ones, [the model decides how to stop](https://fal.ai/docs/api-reference/inference-api/queue/cancel). Charges after cancelling are unverified.
- **Typical time:** fal reports [6 seconds](https://fal.ai/learn/tools/ai-video-generators) for an 8-second 1080p H3 Max clip. This is the seller's own figure. No first-party time was found for Kling 4.5 or Seedance 2.6 Flash.
- **Failure or refusal:** fal says [you pay only for successful outputs](https://fal.ai/docs/documentation/model-apis/pricing) and server errors are free. Its [FAQ](https://fal.ai/docs/documentation/model-apis/faq) adds that rejected inputs "may still be charged" if processing had started. Content refusals use [that same error type](https://fal.ai/docs/documentation/model-apis/errors), so we can't promise they are free.
- **Storage:** files last [at least 7 days](https://fal.ai/docs/documentation/model-apis/faq) by default, and **anyone with the link can open them** unless access is restricted.

## Who can use them

| | Gemini | fal.ai |
| - | - | - |
| Billing | No free tier for video. Needs [Tier 1](https://ai.google.dev/gemini-api/docs/rate-limits), usually a $5 prepayment | [Prepaid credits](https://fal.ai/docs/documentation/model-apis/pricing), which expire after 365 days |
| Limits | Tier 1: **8 requests a minute, 40 a day**. Tier 2: 16 and 200 | [2 at once](https://fal.ai/docs/documentation/model-apis/faq) for new accounts, rising to 40 with purchases |
| Region | [Listed countries only](https://ai.google.dev/gemini-api/docs/available-regions), including Saudi Arabia, the UAE, Egypt, Jordan, Iraq, Lebanon and Syria | No country list found; unverified |
| Age | [18+, and not for apps likely to be used by under-18s](https://ai.google.dev/gemini-api/terms) | [18+](https://fal.ai/legal/terms-of-service) |

Gemini's image uploads have [further limits](https://ai.google.dev/gemini-api/docs/omni#limitations): no images of certain recognisable people anywhere, and none of minors in the EEA, Switzerland or the UK.

## Commercial use and watermarks

- **Gemini:** Google [does not claim ownership](https://ai.google.dev/gemini-api/terms) of results. Every video carries [SynthID](https://ai.google.dev/gemini-api/docs/omni#tech-details), a hidden mark that viewers can't see but software can detect.
- **fal:** the pages for [H3 Max](https://fal.ai/models/minimax/h3-max/text-to-video), [Kling 4.5](https://fal.ai/models/kling/v4.5-preview/text-to-video) and [Seedance 2.6 Flash](https://fal.ai/models/bytedance/seedance-2.6/flash/text-to-video) are all labelled "Commercial use".
- **Kling:** its own API makes a visible watermark [only if asked](https://kling.ai/document-api/api/video/4-5-preview/text-to-video/create-text-to-video).
- Hidden marks on the three fal models are unverified.

## Terms to check before adding a Provider

This is a reading of the terms, not legal advice.

- **fal** [forbids](https://fal.ai/legal/terms-of-service) sharing individual account credentials and using the service "for the benefit of any third party". It also allows products built on its API. Whether a User may give us their own key is unclear, so **ask fal before building**.
- **Runway** requires apps to [prominently display "Powered by Runway"](https://runwayml.com/terms-of-use), and says API keys are for the account holder's use only.

## Options not shortlisted

| Option | 8s cost | Why not |
| - | - | - |
| Veo 3.1 through Google Cloud | Not priced | Still offered on [Google's enterprise platform](https://ai.google.dev/gemini-api/docs/video), a separate setup from the Gemini key Users have |
| [Runway](https://docs.dev.runwayml.com/guides/pricing) (one key, many models) | Gemini Omni 720p $0.56; Gen-4.5 $0.96 | [Charges for some refused requests](https://docs.dev.runwayml.com/errors/task-failures) and [can suspend accounts](https://docs.dev.runwayml.com/api-details/moderation) for too many. Branding rule above. Links expire in [24 to 48 hours](https://docs.dev.runwayml.com/assets/outputs). Good second choice to fal |
| [Kling direct](https://kling.ai/document-api/pricing/base/video) | Kling 4.5 1080p $1.97 | Same price as fal for one model family. [Top-ups are non-refundable](https://kling.ai/document-api/guides/protocols/paid-service). Keeps files 30 days |
| Kling 4.0 on [fal](https://fal.ai/models/kling/v4/image-to-video/llms.txt) | $1.26 at 720p, $1.88 at 1080p | The stable fallback if 4.5's preview status is a problem, but [Arabic is not on its language list](https://kling.ai/document-api/api/usage-guide/kling-4-0) |
| [Grok Imagine 1.5](https://docs.x.ai/developers/models/grok-imagine-video-1.5) | $0.64 at the one listed rate | Square video and sound, but a new key for one model family, and no language list found. Worth another look if fal's terms rule it out |
| [Muse Video 2](https://fal.ai/models/meta/muse-video-2/text-to-video/llms.txt) on fal | $0.64 at 720p | 720p only. Easy to add to a fal test |
| [Luma Ray 3.2](https://lumalabs.ai/api) | 720p: 100 credits for 5s, 300 for 10s | 1080p costs four times as much. The dollar value of a credit was not verified |
| [Replicate](https://replicate.com/google/gemini-omni-1.2-flash) (one key, many models) | Gemini Omni: $0.84 at 720p, $1.24 at 1080p | Dearer than Google or fal for the same model. Deletes API results [after an hour](https://replicate.com/docs/topics/predictions/data-retention) |
| Seedance 2.6 (full) on [fal](https://fal.ai/models/bytedance/seedance-2.6/text-to-video/llms.txt) | $4.04 at 720p, $9.95 at 1080p | Too expensive for a routine clip |

## What this means for the plan

1. **Users with only an OpenAI key can't make videos.** They need a Gemini or fal key.
2. **Square video needs a decision:** crop or pad Gemini's output, leave square out, or add fal.
3. **Our time limits need changing.** Calls stop after 2 minutes and unfinished work is marked failed after 5. Both may be too short for video.
4. **ADR 0002 deserves another look.** It accepts that a restart can lose a paid Generation. fal, and possibly Gemini, let us save an ID and collect the result later, which could avoid that without a job queue.
5. **Gemini's 40 a day on Tier 1** is the User's own limit. Agent Limits and error messages should allow for it.
6. **Copy results straight away.** No Provider here should be treated as storage.

## Also found: our image model is being retired

OpenAI will shut down `gpt-image-2`, which `backend/app/services/presets.py` uses, on [10 February 2027](https://developers.openai.com/api/docs/deprecations#2026-11-10-gpt-image-2). It recommends `gpt-image-2.6-sunburst` or `gpt-image-2.6-flare`. This is separate from video and needs its own ticket.

## Still unverified

- Whether Gemini Omni supports background mode, and what cancelling costs.
- Whether fal charges for content refusals, its minimum top-up, and its country limits.
- Whether fal's terms allow Users to give us their keys.
- Whether H3 Max speaks Arabic as well as the base H3 model it was built from.
- Real quality, logo and text accuracy, Arabic speech and typical speed. These need the paid tests.
