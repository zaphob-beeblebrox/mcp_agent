import asyncio
import json
import logging
import os
import re

import requests
from agents.mcp import MCPServerStdio, MCPServer
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------
# Config
# ---------------------------
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "deepseek-r1:8b")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
MAX_HISTORY_TURNS = 20       # max user+assistant turn pairs to keep
MAX_TOOL_RESULT_CHARS = 8000  # truncate large tool results


# ---------------------------
# JSON extraction helper
# ---------------------------
def extract_json(text: str) -> dict | None:
    # Strip DeepSeek R1 <think>...</think> blocks before parsing
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except (json.JSONDecodeError, ValueError):
            logger.debug("Regex-matched JSON block failed to parse.")

    return None


# ---------------------------
# Ollama Client
# ---------------------------
class OllamaClient:
    def __init__(self, model: str = OLLAMA_MODEL, base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url
        logger.info(f"OllamaClient initialised — model: {self.model}, base: {self.base_url}")

    def chat(self, messages: list[dict], system_prompt: str) -> str:
        full_messages = [{"role": "system", "content": system_prompt}] + messages

        try:
            response = requests.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "messages": full_messages,
                    "stream": False,
                    "options": {"temperature": 0.1},
                },
                timeout=120,
            )
            response.raise_for_status()
        except requests.exceptions.ConnectionError:
            raise RuntimeError(
                f"Could not connect to Ollama at {self.base_url}. Is it running?"
            )
        except requests.exceptions.HTTPError as e:
            raise RuntimeError(f"Ollama returned an error: {e}")

        data = response.json()
        return data["message"]["content"]


# ---------------------------
# History management
# ---------------------------
def trim_history(history: list[dict], max_turns: int) -> list[dict]:
    """Keep only the most recent `max_turns` user/assistant pairs."""
    # Each turn is 2 messages (user + assistant), but tool messages are extras.
    # Simple approach: cap total message count at max_turns * 2.
    cap = max_turns * 2
    if len(history) > cap:
        logger.debug(f"Trimming history from {len(history)} to {cap} messages.")
        return history[-cap:]
    return history


# ---------------------------
# Main Application
# ---------------------------
async def main():
    async with MCPServerStdio(
        name="YouTube MCP Server",
        params={
            "command": "uv",
            "args": ["run", "mcp-server/yt-mcp.py"],
        },
    ) as server:
        print("=== YouTube MCP + Ollama Agent ===")
        print(f"Model : {OLLAMA_MODEL}")
        print("Type 'exit' to quit\n")

        await run(server, model=OLLAMA_MODEL)


# ---------------------------
# Chat / Agent Loop
# ---------------------------
async def run(mcp_server: MCPServer, model: str = OLLAMA_MODEL):
    ollama = OllamaClient(model=model)

    # Get system prompt from MCP
    prompt = await mcp_server.get_prompt("system_prompt")
    system_prompt_text = prompt.messages[0].content.text

    input_items: list[dict] = []

    while True:
        user_input = input("\nUser: ").strip()

        if not user_input:
            continue

        if user_input.lower() in ["exit", "quit"]:
            print("Goodbye!")
            break

        input_items.append({"role": "user", "content": user_input})

        # ---------------------------
        # Tool Loop (multi-step)
        # ---------------------------
        while True:
            input_items = trim_history(input_items, MAX_HISTORY_TURNS)

            try:
                response = ollama.chat(input_items, system_prompt_text)
            except RuntimeError as e:
                print(f"\n[ERROR] {e}")
                break

            tool_call = extract_json(response)

            if tool_call and "tool" in tool_call:
                logger.debug("Tool call detected: %s", tool_call)
                tool_name = tool_call["tool"]
                args = tool_call.get("arguments", {})

                print(f"\n-- Calling tool: {tool_name}")

                try:
                    tool_result = await mcp_server.call_tool(tool_name, args)
                    tool_result_text = str(tool_result)

                    if len(tool_result_text) > MAX_TOOL_RESULT_CHARS:
                        logger.debug(
                            "Tool result truncated from %d to %d chars.",
                            len(tool_result_text),
                            MAX_TOOL_RESULT_CHARS,
                        )
                        tool_result_text = (
                            tool_result_text[:MAX_TOOL_RESULT_CHARS]
                            + "\n... [truncated]"
                        )

                except Exception as e:
                    tool_result_text = f"Tool error: {e}"
                    logger.warning("Tool '%s' raised: %s", tool_name, e)

                print("-- Tool result received")

                input_items.append({"role": "assistant", "content": response})
                input_items.append(
                    {"role": "user", "content": f"Tool result: {tool_result_text}"}
                )

                continue  # allow multi-step tool usage

            else:
                print("\nAgent:", response)
                input_items.append({"role": "assistant", "content": response})
                break  # exit tool loop

# ---------------------------
# Entry Point
# ---------------------------
if __name__ == "__main__":
    asyncio.run(main())