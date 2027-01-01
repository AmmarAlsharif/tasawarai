# Can our hosting process, store and play videos, and at what cost?

Research for [issue #23](https://github.com/AmmarAlsharif/tasawarai/issues/23). All sources and prices were checked on 2027-01-01. This file reports facts and trade-offs; the choices belong to later tickets.

## Answer

**Yes. The current setup can stamp, store and play short clips, and hosting is cheap.**

- **Stamping:** ffmpeg stamped an 8 second 1080p clip in 26 s on 1 CPU, 15 s on 2 and 6 s on 8, using 0.5 to 0.8 GB of memory. A faster setting roughly halves the time. A poster image takes under half a second.
- **Bunny's limits:** a standard account allows 8 CPUs and 32 GiB per instance, which is ample. A trial account allows 1 CPU and 4 GiB, which works but would slow the web app during a stamp.
- **Main risk:** a deploy or scale-down gives running work about 30 seconds to finish. Stamping can fit in that. Waiting minutes for a Provider cannot.
- **Storage:** Supabase works, and seeking works. The current bucket would reject every video: it allows only images, up to 5 MB.
- **Cost:** at 1080p and 5 plays per clip, Supabase adds about $0 a month at 100 or 1,000 clips and about $7 at 10,000, rising to about $35 after a year of keeping everything. This assumes the Pro plan with its allowances unused.
- **Alternatives:** Bunny Storage is cheaper per GB, but the saving is only a few dollars until clips are watched a lot. Bunny Stream doesn't fit our logo rule well, because its watermark is set per library, not per video.

## 1. Stamping the logo and making a poster

### What it involves

The picture has to be decoded, drawn on and encoded again. Sound can be copied unchanged. Pillow, which stamps our images today, doesn't read or write MP4 video, so a video tool is needed.

The test matched today's image stamp: 15% of the width, 70% opacity, 20 px from the bottom right corner. Core command:

```sh
ffmpeg -threads 2 -i clip.mp4 -i logo.png -filter_complex_threads 2 -filter_complex \
  "[1:v]scale=288:-1:flags=lanczos,colorchannelmixer=aa=0.7[l];[0:v][l]overlay=W-w-20:H-h-20:format=auto,format=yuv420p" \
  -c:v libx264 -preset medium -crf 20 -threads 2 -c:a copy -movflags +faststart out.mp4
```

### Measured results

**Machine:** Intel Core i5-10500 (3.1 GHz, 12 threads), in Docker containers limited with `--cpus` and `--memory=4g`. **Tool:** ffmpeg 7.1.6 from Debian. **Clip:** synthetic, 8 s, 24 fps, H.264 with AAC sound; detailed motion plus light grain, 5.2 MB at 720p and 10.0 MB at 1080p. ffmpeg threads were set to the CPU limit. Each row is the slower of two runs.

| Clip | Setting | 1 CPU | 2 CPUs | 8 CPUs | Peak memory (1 / 2 / 8 CPUs) | Output |
| --- | --- | --- | --- | --- | --- | --- |
| 720p | medium, CRF 20 | 11.5 s | 6.7 s | 2.7 s | 309 / 341 / 439 MB | 5.8 MB |
| 720p | veryfast, CRF 20 | 5.4 s | 3.2 s | 1.5 s | 194 / 228 / 310 MB | 5.5 MB |
| 1080p | medium, CRF 20 | 26.0 s | 15.1 s | 6.0 s | 546 / 601 / 775 MB | 11.5 MB |
| 1080p | veryfast, CRF 20 | 12.0 s | 7.5 s | 2.7 s | 324 / 390 / 548 MB | 11.0 MB |
| 1080p | medium, CRF 23 | 22.3 s | 13.4 s | 5.2 s | 543 / 601 / 769 MB | 8.9 MB |

Memory is ffmpeg alone, not the web app beside it. CRF is a quality target: lower means better and larger.

- **Poster:** one frame took 0.2 s at 720p and 0.4 s at 1080p. Size was 42 KB and 79 KB as WebP, or 68 KB and 129 KB as JPEG.
- **Thread count matters:** left on automatic with a 1 CPU limit, the 1080p stamp took 41 s and 1.08 GB instead of 26 s and 0.55 GB. Bunny gives [the same warning](https://bunny.net/docs/magic-containers/limits), because programs there can see all of the host's cores.
- **Logo colours held:** on a plain 1080p test clip with no opacity applied, solid logo colours came back within 2 levels out of 255. Small coloured detail may soften, because normal video stores colour at half resolution.

**Limits of the test:** it used one synthetic clip, on a desktop CPU. Bunny's CPU speed, real Provider clips and several stamps at once were not measured.

### Tool choices

| Option | Added image size | Notes |
| --- | --- | --- |
| Debian `ffmpeg` package | **450 MB** (measured on our image) | Gets Debian security updates. Pulls in many unused libraries |
| [`imageio-ffmpeg`](https://pypi.org/project/imageio-ffmpeg/) Python package | **178 MB** (measured); [68 MB download](https://pypi.org/pypi/imageio-ffmpeg/json) | Bundles one ffmpeg program. Same speed here. Updates depend on the package |
| [PyAV](https://pypi.org/project/av/) Python package | [30 MB download](https://pypi.org/pypi/av/json); installed size not measured | Python library rather than a command. Not tested |
| A custom, trimmed ffmpeg build | Not measured | Likely smallest, but ours to build and patch |

For scale, the local `tasawarai:latest` image shows as 784 MB in Docker; `docs/docker.md` says about 560 MB.

### Licence

- ffmpeg is LGPL by default, but [the GPL applies to all of it](https://www.ffmpeg.org/legal.html) when GPL parts such as the x264 encoder are included. Both tested builds are GPL builds.
- The GPL [allows private use without releasing source](https://www.gnu.org/licenses/gpl-faq.html#GPLRequireSourcePostedPublic). Obligations begin when a copy is distributed, so publishing our container image publicly would matter.
- H.264 is also covered by patents. Via LA's [published terms](https://www.via-la.com/licensing-2/avc-h-264/) list no royalty for the first 100,000 encoder or decoder units, or for titles of 12 minutes or less sold one by one. Whether and how those terms apply to us is **unverified** and is a legal question.

## 2. Running it on Bunny Magic Containers

### Limits

From [Bunny's limits page](https://bunny.net/docs/magic-containers/limits):

| Per instance | Standard account | Trial account |
| --- | --- | --- |
| CPU | 8 | 1 |
| Memory | 32 GiB | 4 GiB |
| Temporary disk | 10 GiB per container | 10 GiB per container |
| Instances per region | up to 10 | up to 3 |

Our account type was not checked. Going over the memory limit [stops and restarts the container](https://bunny.net/docs/magic-containers/restart-policy), which would take the web app down with it. A cap on simultaneous stamps would bound this: two 1080p stamps at 2 threads need about 1.2 GB.

CPU is billed by use at [$0.02 per CPU-hour](https://bunny.net/docs/magic-containers/pricing). A 1080p stamp used 26 to 40 CPU-seconds, so about **$0.0001 to $0.0002 per clip**, or about $2 per 10,000.

### What happens to running work

| Event | What Bunny does | Effect on a video |
| --- | --- | --- |
| Deploy | [Starts new instances, then removes old ones](https://bunny.net/docs/magic-containers/rolling-updates) | Work on the old instance must end within the grace period |
| Scale-down | Same [stop signal and grace period](https://bunny.net/docs/magic-containers/graceful-shutdown) | Same. The docs don't say which instance is removed |
| Crash or out of memory | [Restarts in about 6 s with an empty disk](https://bunny.net/docs/magic-containers/restart-policy) | Running work and temporary files are lost |

- **Grace period:** [30 seconds by default](https://bunny.net/docs/magic-containers/graceful-shutdown), or 1 second for apps created before 1 February 2026. It can be changed through Bunny's API; the maximum isn't documented. Our Dockerfile dates from 22 February 2026, so 30 seconds is likely but **unverified**.
- **Scaling follows CPU use.** [The autoscaler](https://bunny.net/docs/magic-containers/autoscaling) adds instances when CPU is high and removes them when it is low. Stamping could trigger growth, and an instance that is only waiting for a Provider looks idle. Setting the minimum and maximum to the same number avoids scale-down.
- **Uvicorn already waits** for [open requests and background tasks](https://github.com/encode/uvicorn/blob/master/docs/server-behavior.md#graceful-process-shutdown) on shutdown, but Bunny's cut-off still wins.

### How this meets ADR 0002

ADR 0002 accepts that a restart can lose a Generation under way. Two things differ for video:

- **The wait is longer**, so each deploy has more chance of interrupting one, and a lost clip costs the User more than a lost image.
- **Some losses may be recoverable.** Google, for example, [keeps generated videos for 2 days](https://ai.google.dev/gemini-api/docs/veo). If a Provider's job ID were saved in the database, another instance could collect the finished clip without paying again. That doesn't need a job queue, but it does go beyond what the ADR describes.

### Code that assumes images today

- [`generations.py`](https://github.com/AmmarAlsharif/tasawarai/blob/master/backend/app/routers/generations.py) stamps and uploads directly inside an async request. Done the same way, a 6 to 26 s stamp would freeze the backend for every User. It would need its own process.
- The web request gives up after 290 s, and each Provider call after 120 s.
- The Supabase storage client times out after 30 s, and uploads are PNG only.

## 3. Supabase Storage

| Topic | Fact |
| --- | --- |
| File size | [50 MB on Free, up to 500 GB on Pro](https://supabase.com/docs/guides/storage/uploads/file-limits). A bucket can set a lower limit |
| Our bucket | 5 MB, and only PNG, JPEG and WebP (migrations 00009 and 00011). Needs a change, or a second bucket |
| Upload | [Standard upload suits files up to 6 MB](https://supabase.com/docs/guides/storage/uploads/standard-uploads) and accepts up to 5 GB. [Resumable upload](https://supabase.com/docs/guides/storage/uploads/resumable-uploads) is advised above 6 MB |
| Seeking | **Works.** A live request to one of Supabase's own public files returned `206 Partial Content` with the right byte range, both uncached and cached. Their [source code](https://github.com/supabase/storage/blob/master/src/storage/renderer/renderer.ts) supports it too |
| Links | [Public buckets give a plain permanent link](https://supabase.com/docs/guides/storage/serving/downloads); add `?download=name.mp4` to force a download. Anyone with the link can watch |
| Deleting | The CDN copy can last [up to 60 seconds](https://supabase.com/docs/guides/storage/cdn/smart-cdn); browsers may keep theirs longer |
| Price (Pro) | [100 GB storage included, then $0.0213/GB](https://supabase.com/docs/guides/storage/pricing). [250 GB uncached and 250 GB cached transfer included, then $0.09 and $0.03/GB](https://supabase.com/docs/guides/platform/manage-your-usage/egress) |
| Free plan | 1 GB storage, and 5 GB uncached plus 5 GB cached transfer. That is about 83 clips at 12 MB |

Supabase stores and serves the file as it is. I found no video conversion feature in the Storage pages read, so the poster and the final size must be made by us. `+faststart` in the command above puts the index first, so playback can begin before the whole file arrives.

## 4. File sizes and monthly cost

### Typical sizes

I found no Provider that publishes file sizes or bitrates, so these are **assumptions**, to be replaced once real test clips exist:

| Case | Bitrate | 8 s clip | Basis |
| --- | --- | --- | --- |
| 720p | 6 Mbps | 6 MB | Close to the 4.5 to 5.8 MB measured |
| 1080p | 12 Mbps | 12 MB | Close to the 8.9 to 11.5 MB measured |
| Heavy | 25 Mbps | 25 MB | Instagram's [maximum video bitrate](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media) |

### Assumptions

- "Clips" means new clips **per month**, all kept. Month 12 therefore stores 12 months of clips.
- One stamped file per clip. Keeping the unstamped original too would double storage. Posters are ignored, at under 1% of the total.
- Each clip is fully played or downloaded 5 times in its month. On Supabase, the first play is uncached and the other 4 are cached.
- Supabase is on Pro with its allowances unused. They are shared with images and the database, so the real bill may be higher.
- Bunny Storage uses one region and Standard delivery in Europe or North America, at [$0.01/GB stored](https://bunny.net/docs/storage/pricing) and [$0.01/GB delivered](https://bunny.net/pricing/).

### Worked example: 10,000 clips at 1080p

- Stored in month 1: 10,000 × 12 MB = 120 GB. Delivered: 120 × 5 = 600 GB.
- **Supabase, month 1:** storage (120 − 100) × $0.0213 = $0.43. Uncached 120 GB is within 250. Cached (480 − 250) × $0.03 = $6.90. **Total $7.33.**
- **Supabase, month 12:** storage (1,440 − 100) × $0.0213 = $28.54, plus $6.90. **Total $35.44.**
- **Bunny Storage, month 1:** 120 × $0.01 + 600 × $0.01 = **$7.20**. Month 12: $14.40 + $6.00 = **$20.40**.

### Added monthly cost (month 1 → month 12)

| New clips a month | Size | Supabase Pro | Supabase, no allowance left | Bunny Storage |
| --- | --- | --- | --- | --- |
| 100 | 6 MB | $0 → $0 | $0.14 → $0.28 | $0.04 → $0.10 |
| 100 | 12 MB | $0 → $0 | $0.28 → $0.56 | $0.07 → $0.20 |
| 1,000 | 6 MB | $0 → $0 | $1.39 → $2.79 | $0.36 → $1.02 |
| 1,000 | 12 MB | $0 → $0.94 | $2.78 → $5.59 | $0.72 → $2.04 |
| 10,000 | 6 MB | $0 → $13.21 | $13.88 → $27.94 | $3.60 → $10.20 |
| 10,000 | 12 MB | $7.33 → $35.44 | $27.76 → $55.87 | $7.20 → $20.40 |
| 10,000 | 25 MB | $25.70 → $84.27 | $57.83 → $116.40 | $15.00 → $42.50 |

Extra processing and upload from the container add about $3 at 10,000 clips of 1080p: roughly $2 of CPU and $1.20 of transfer. Supabase's $25 base fee is not included. Bunny has a $1 monthly minimum across the whole account.

**Views matter more than clips.** At 50 plays per clip instead of 5, 10,000 clips at 1080p cost about $169 on Supabase or $61 on Bunny in month 1. This would happen only if people embed our links publicly. Clips uploaded to Instagram or TikTok are served by those platforms.

## 5. Would Bunny's own services be better?

| | Supabase Storage | Bunny Storage + CDN | Bunny Stream |
| --- | --- | --- | --- |
| Setup | Already in use | New service, key and links | New service, key, player and status updates |
| Logo per Brand | We stamp | We stamp | [One watermark per library](https://bunny.net/docs/stream/encoding#watermark), fixed before upload |
| Poster | We make it | We make it | [Made automatically](https://bunny.net/docs/stream/storage-structure) |
| Several qualities | No | No | [Yes, free](https://bunny.net/docs/stream/encoding) |
| Ready when | Uploaded | Uploaded | Free queue may take [hours to days at busy times](https://bunny.net/docs/stream/encoding#why-are-my-videos-taking-so-long-to-encode) |
| Price | Section 4 | Lower per GB | [Same storage and delivery rates](https://bunny.net/docs/stream/pricing), but stores several copies |

- **Bunny Storage** is clearly cheaper only with heavy viewing or a large archive. Until then it saves a few dollars and adds a second place where files live and must be deleted. Its Volume network halves delivery to [$0.005/GB](https://bunny.net/pricing/).
- **Bunny Stream** could do the stamping only with one library per Brand, and I found no stated limit on libraries. Its published settings cover watermark position and size, not opacity. We could stamp first and use it only for playback, but adaptive quality adds little to an 8 second clip.
- **Skipping Stream's queue** needs Premium Encoding at [$0.05 per output minute](https://bunny.net/docs/stream/pricing) for 720p or 1080p. At 10,000 clips in one quality: 10,000 × 8 ÷ 60 × $0.05 = **$67 a month**, if billed by the second (unverified).

## Not verified

- Our Bunny account type, grace period and instance count, and our Supabase plan. Real accounts were not touched.
- Stamping speed on Bunny's hardware, and its effect on the web app under load.
- File sizes of real Provider clips.
- Which instance Bunny removes when scaling down, and the longest grace period it allows.
- How H.264 patent terms apply to us.

## Questions for later tickets

1. Should a Provider's job ID be saved, so a restart can collect a paid clip instead of losing it? This touches ADR 0002.
2. Do we keep the unstamped original? It doubles storage, but lets a User change the logo without paying a Provider again.
3. Is a permanent public link acceptable for videos, as it is for images?
4. How many stamps may run at once, and what happens to the next one?
5. Is there a limit on how long clips are kept? Storage is what grows each month.
