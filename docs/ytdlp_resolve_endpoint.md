# yt-dlp Resolve Endpoint

Resolves a video/audio URL (YouTube, Vimeo, etc.) and returns available formats with metadata. Requires `yt-dlp` installed on the server.

## Endpoint

**`GET /yt-dlp/resolve?url=<encoded-url>`**

## Response

```json
{
  "title": "Video Title",
  "extractor": "youtube",
  "durationText": "3:45",
  "formats": [
    {
      "id": "137",
      "ext": "mp4",
      "url": "https://...",
      "label": "1080p",
      "formatNote": "1080p",
      "resolution": "1920x1080",
      "height": 1080,
      "fileSizeLabel": "150.2 MB"
    }
  ]
}
```

### Fields

| Field | Type | Description |
|---|---|---|
| `title` | string | Video title from the page |
| `extractor` | string | Source site key (`youtube`, `vimeo`, etc.) |
| `durationText` | string | Human-readable duration (`H:MM:SS` or `M:SS`) |
| `formats` | array | Available media formats (max 40 entries, sorted by height descending) |

Each format object:

| Field | Type | Description |
|---|---|---|
| `id` | string | yt-dlp format ID (e.g. `"137+140"`) |
| `ext` | string | File extension (`mp4`, `webm`, etc.) |
| `url` | string | Direct media URL (expires if signed) |
| `label` | string | Human label (e.g. `"1080p"`, `"audio only"`) |
| `formatNote` | string | Raw format note from yt-dlp |
| `resolution` | string | Resolution string (`"1920x1080"` or `"audio only"`) |
| `height` | number | Video height in pixels (`null` for audio-only) |
| `fileSizeLabel` | string | Human-readable size (`"150.2 MB"`) |

### Errors

| Status | Meaning |
|---|---|
| `400` | Missing `url` parameter |
| `502` | yt-dlp failed, returned invalid JSON, or unexpected error |
| `504` | yt-dlp timed out (60s limit) |

## Examples

```bash
curl "http://localhost:8080/yt-dlp/resolve?url=https://www.youtube.com/watch?v=dQw4w9WgXcQ"
```
