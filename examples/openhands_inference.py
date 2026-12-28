"""Private stdio adapter for OpenHands LLM inference. No agent, tools or filesystem API."""
import json
import os
import sys
from urllib import request, error

MODEL = "claude-opus-5-5"
SDK_MODEL = "openhands/" + MODEL
PROXY = "https://llm-proxy.app.all-hands.dev"
VERSION = "1.73.1"


def select(names):
    if not any(name in (MODEL, SDK_MODEL) for name in names):
        raise ValueError("OpenHands did not list the exact requested Opus 5.5 ID")
    return MODEL


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def account(key):
    """Read-only account check. Never send task data or a prompt here."""
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect())
    req = request.Request(PROXY + "/models", headers={"Authorization":"Bearer "+key})
    try:
        with opener.open(req, timeout=20) as response:
            data = json.loads(response.read(2_000_001))
    except error.HTTPError as exc:
        raise RuntimeError(f"OpenHands model list HTTP {exc.code}. Check LLM key and account access.") from None
    except (OSError, ValueError):
        raise RuntimeError("OpenHands model list unavailable") from None
    if not isinstance(data,dict) or not isinstance(data.get("data"),list):
        raise ValueError("unrecognized model catalog")
    return select(item.get("id") for item in data["data"] if isinstance(item,dict))


def sdk_env():
    env = {k:os.environ[k] for k in ("PATH","LANG","LC_ALL","TMPDIR") if k in os.environ}
    env.update(LITELLM_LOCAL_MODEL_COST_MAP="True", OPENHANDS_SUPPRESS_BANNER="1",
               OTEL_SDK_DISABLED="true", DO_NOT_TRACK="1", TOKENIZERS_PARALLELISM="false")
    return env


def client(key):
    from importlib.metadata import version
    from openhands.sdk import LLM
    from openhands.sdk.llm.utils.openhands_provider import litellm_call_kwargs, VERIFIED_MODELS
    if version("openhands-sdk") != VERSION:
        raise RuntimeError("review changed SDK version")
    select(VERIFIED_MODELS["openhands"])
    llm = LLM(model=SDK_MODEL,api_key=key,num_retries=0,timeout=150,stream=False,
              max_output_tokens=8192,log_completions_to_file=False)
    route = litellm_call_kwargs(llm.model,llm.base_url)
    if (route.get("model") != "litellm_proxy/"+MODEL or route.get("api_base") != PROXY
            or llm.fallback_strategy is not None or llm.num_retries):
        raise RuntimeError("unapproved provider configuration")
    return llm


def counters(result):
    observed = result.provider_usage
    values = getattr(observed,"tokens",None)
    if not values:
        usage = getattr(result.raw_response,"usage",None)
        fields = ("prompt_tokens","completion_tokens","total_tokens","input_tokens",
                  "output_tokens","cache_read_input_tokens","cache_creation_input_tokens")
        values = {}
        for field in fields:
            n = usage.get(field) if isinstance(usage,dict) else getattr(usage,field,None)
            if type(n) is int and n >= 0:
                values[field] = n
        details = usage.get("prompt_tokens_details") if isinstance(usage,dict) else getattr(usage,"prompt_tokens_details",None)
        cached = details.get("cached_tokens") if isinstance(details,dict) else getattr(details,"cached_tokens",None)
        if type(cached) is int and cached >= 0:
            values["cached_tokens"] = cached
    return {"tokens":values or None,"reported_cost":getattr(observed,"cost",None)}


def complete(llm, payload):
    from openhands.sdk import Message, TextContent, ImageContent
    content = [TextContent(text=payload["text"])]
    if payload["images"]:
        content.append(ImageContent(image_urls=payload["images"]))
    messages = [Message(role="system",content=[TextContent(text=payload["system"])]),
                Message(role="user",content=content)]
    result = llm.completion(messages=messages,tools=None,add_summary=False,num_retries=0)
    if result.message.tool_calls:
        raise ValueError("native tools are disabled")
    reply = "".join(block.text for block in result.message.content if isinstance(block,TextContent))
    observed = result.provider_usage
    raw = result.raw_response
    labels = [label for label in (getattr(observed,"model",None),getattr(raw,"model",None)) if label]
    if not labels or any(label not in (MODEL,SDK_MODEL,"anthropic/"+MODEL,
                                      "litellm_proxy/"+MODEL) for label in labels):
        raise ValueError("provider did not confirm the pinned model")
    usage = counters(result)
    return {"model":MODEL,"text":reply,"usage":usage}


def serve():
    # Redirect SDK diagnostics away from the framed channel. No transcript files.
    channel = sys.stdout
    sys.stdout = sys.stderr
    def send(value):
        print(json.dumps(value,ensure_ascii=False,allow_nan=False),file=channel,flush=True)
    try:
        key = json.loads(sys.stdin.readline())["key"]
        llm = client(key)
        send({"ready":SDK_MODEL})
        for line in sys.stdin:
            send(complete(llm,json.loads(line)))
    except Exception as exc:
        code = getattr(exc,"status_code",None)
        send({"error":type(exc).__name__,"http":code if type(code) is int else None})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(serve())
