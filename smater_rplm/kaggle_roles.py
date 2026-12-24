"""Separate Smater solver and verifier channels. Only a hosted Kaggle actor handles inference."""
from contextlib import contextmanager, ExitStack
from contextvars import copy_context
import base64
import ipaddress
import json
import subprocess
from threading import Lock

from .kaggle_bridge import proxy
from .kaggle_results import NEON


def check_gateway(host):
    ip = ipaddress.IPv4Address(host)
    if not any(ip in ipaddress.ip_network(network) for network in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("expected a private Docker bridge gateway")
    return str(ip)


def docker_gateway():
    value = subprocess.check_output(["docker", "network", "inspect", "bridge", "--format",
        "{{range .IPAM.Config}}{{.Gateway}} {{end}}"], text=True, timeout=15)
    return check_gateway(value.split()[0])


def parts(content):
    if isinstance(content, str):
        return content, []
    if not isinstance(content, list) or not content:
        raise ValueError("empty content")
    texts, images = [], []
    for item in content:
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            texts.append(item["text"])
        elif item.get("type") == "image_url":
            kind, _, payload = item["image_url"]["url"].partition(",")
            types = {"data:image/png;base64": ("png", b"\x89PNG\r\n\x1a\n"),
                     "data:image/jpeg;base64": ("jpeg", b"\xff\xd8\xff")}
            if kind not in types or not base64.b64decode(payload, validate=True).startswith(types[kind][1]):
                raise ValueError("only inline PNG/JPEG")
            images.append((types[kind][0], payload))
        else:
            raise ValueError("unsupported content")
    return "\n".join(texts), images


@contextmanager
def hosted_routes(ask, *, needs_judge, linux_verifier=False):
    """Expose OpenAI chat on two authenticated local ports. No inherited API credentials.

    Usage fields here are byte estimates for the inner scheduling budget only.
    Use the downloaded Kaggle conversations for actual tokens and charges.
    """
    counts = {"solver": 0, "judge": 0}
    lock = Lock()
    context = copy_context()
    stopped = False

    class Channel:
        def __init__(self, role):
            self.role = role

        def call(self, data):
            nonlocal stopped
            expected = NEON if self.role == "judge" else NEON.split("/")[1]
            if (not isinstance(data, dict) or data.get("model") != expected or
                    data.get("stream", False) is not False or
                    set(data) - {"messages", "model", "max_tokens", "max_completion_tokens",
                                 "temperature", "stream"} or
                    ("max_tokens" in data and "max_completion_tokens" in data)):
                raise ValueError("unsupported chat request")
            messages = data.get("messages")
            limit = data.get("max_completion_tokens", data.get("max_tokens", 4096))
            if not isinstance(messages, list) or not messages or type(limit) is not int or limit <= 0:
                raise ValueError("invalid chat limits")
            with lock:
                if stopped:
                    raise RuntimeError("uncertain earlier call")
                try:
                    answer = context.run(ask, self.role, messages, limit)
                    if not isinstance(answer, str) or not answer.strip():
                        raise ValueError("empty reply")
                except Exception:
                    stopped = True
                    raise
                counts[self.role] += 1
            prompt = len(json.dumps(messages, ensure_ascii=False).encode())
            output = len(answer.encode())
            return {"model": expected, "object":"chat.completion",
                    "choices":[{"index":0, "message":{"role":"assistant","content":answer},
                                "finish_reason":"stop"}],
                    "usage":{"prompt_tokens":prompt, "completion_tokens":output,
                             "total_tokens":prompt + output}}

    with ExitStack() as stack:
        base, key = stack.enter_context(proxy(Channel("solver")))
        env = {"MODEL_PROXY_URL": base, "MODEL_PROXY_KEY": key}
        if needs_judge:
            judge, credential = stack.enter_context(proxy(Channel("judge"), docker_judge=linux_verifier))
            env.update(JUDGE_BASE_URL=judge + "/v1", JUDGE_API_KEY=credential, JUDGE_MODEL=NEON)
        yield env, counts
