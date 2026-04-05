# Import FastMCP (framework to create MCP servers with tools + prompts)
from mcp.server.fastmcp import FastMCP

# Library to fetch YouTube transcripts
from youtube_transcript_api import YouTubeTranscriptApi

import re                          # For extracting video ID using regex
import logging
from pathlib import Path           # Robust cross-platform path handling

# Suppress MCP INFO logs to reduce console noise
logging.getLogger("mcp").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Resolved directory of this script — used to locate prompt files
SCRIPT_DIR = Path(__file__).parent

# Preferred transcript languages (tried in order)
TRANSCRIPT_LANGUAGES = ["en", "en-US", "en-GB"]

# Create an MCP server instance
# This server exposes prompts + tools to the agent
mcp = FastMCP("yt-mcp")


# =========================
# SYSTEM PROMPT (INSTRUCTIONS)
# =========================

@mcp.prompt()
def system_prompt() -> str:
    """Instructions for YouTube video agent"""
    return _read_prompt_file("system_instructions")


# =========================
# TOOL 1: FETCH YOUTUBE TRANSCRIPT
# =========================

@mcp.tool()
def fetch_video_transcript(url: str, max_minutes: int = 0) -> str:
    """
    Extract transcript with timestamps from a YouTube video URL.

    Args:
        url:         YouTube video link.
        max_minutes: If > 0, only return transcript up to this many minutes.
                     Defaults to 0 (full transcript).

    Returns:
        Transcript in "[MM:SS] text" format, one entry per line.

    Raises:
        ValueError:  If the URL does not contain a valid video ID.
        RuntimeError: If the transcript cannot be fetched.
    """
    video_id = _extract_video_id(url)

    try:
        ytt_api = YouTubeTranscriptApi()
        transcript = ytt_api.fetch(video_id, languages=TRANSCRIPT_LANGUAGES)
    except Exception as e:
        raise RuntimeError(f"Error fetching transcript for '{video_id}': {e}") from e

    formatted_entries = []
    cutoff_seconds = max_minutes * 60 if max_minutes > 0 else None

    for entry in transcript:
        if cutoff_seconds and entry.start > cutoff_seconds:
            break

        minutes = int(entry.start // 60)
        seconds = int(entry.start % 60)
        timestamp = f"[{minutes:02d}:{seconds:02d}]"
        formatted_entries.append(f"{timestamp} {entry.text}")

    return "\n".join(formatted_entries)


# =========================
# TOOL 2: FETCH WRITING INSTRUCTIONS
# =========================

@mcp.tool()
def fetch_instructions(prompt_name: str) -> str:
    """
    Fetch writing instructions from the prompts folder.

    Example inputs:
        - write_blog_post
        - write_social_post
        - write_video_chapters

    Args:
        prompt_name: Filename (without .md extension) inside the prompts folder.
                     Only alphanumeric characters, hyphens, and underscores allowed.

    Returns:
        Content of the corresponding .md file.

    Raises:
        ValueError:       If prompt_name contains invalid characters.
        FileNotFoundError: If the requested prompt file does not exist.
    """
    return _read_prompt_file(prompt_name)


# =========================
# HELPERS
# =========================

def _extract_video_id(url: str) -> str:
    """Extract the 11-character YouTube video ID from a URL."""
    match = re.search(r'(?:v=|\/)([0-9A-Za-z_-]{11}).*', url)
    if not match:
        raise ValueError(f"Could not extract a video ID from URL: '{url}'")
    return match.group(1)


def _read_prompt_file(prompt_name: str) -> str:
    """
    Safely read a .md file from the prompts directory.

    Validates prompt_name to prevent path traversal attacks.
    """
    if not re.match(r'^[a-zA-Z0-9_-]+$', prompt_name):
        raise ValueError(
            f"Invalid prompt name '{prompt_name}'. "
            "Only alphanumeric characters, hyphens, and underscores are allowed."
        )

    prompt_path = SCRIPT_DIR / "prompts" / f"{prompt_name}.md"

    try:
        return prompt_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FileNotFoundError(
            f"Prompt file not found: '{prompt_path}'. "
            f"Available files: {[p.name for p in (SCRIPT_DIR / 'prompts').glob('*.md')]}"
        ) from None


# =========================
# START SERVER
# =========================

if __name__ == "__main__":
    # Run MCP server using stdio so the agent can connect via MCPServerStdio
    mcp.run(transport="stdio")